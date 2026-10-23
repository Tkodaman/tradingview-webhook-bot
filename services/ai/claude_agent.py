"""CLAUDE KÖPRÜSÜ — çok anahtarlı havuz + sınır-bilinçli dönüş + yedek zincir.

Amaç: haftalık (7 günlük) jeton planlarının sınırına takılmadan Claude'u kullanmak.
  * Anahtar havuzu: CLAUDE_API_KEY (birincil, adres CLAUDE_API_BASE) + CLAUDE_API_KEYS (virgül/satır/noktalı virgülle ayrılmış ek jetonlar).
    Ek giriş 'adres|jeton' biçiminde olabilir (farklı sağlayıcı/adres karışabilir); adres yoksa CLAUDE_API_BASE kullanılır.
  * Sınır algısı: 429 (Retry-After ya da kota/bakiye ifadesi), 402, 401/403, 5xx/zaman aşımı ayrı bekleme süreleriyle anahtarı
    geçici devre dışı bırakır; çağrı sıradaki anahtara geçer.
  * Yedek: tüm anahtarlar bekleme/hata durumundaysa llm_gateway.gemini_chat (Gemini Pro -> Flash) devreye girer (CLAUDE_FALLBACK=0 ile kapanır).
  * Gizlilik: durum çıktısında anahtar metni YOKTUR (yalnız kısa parmak izi).
Bağımlılık: yalnız standart kütüphane (urllib).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from core.logger import logger

DEFAULT_BASE = "https://darkapi.shop/v1"
DEFAULT_MODEL = "claude-sonnet-5"

COOLDOWN_RATE_S = 60.0         # 429 (Retry-After yoksa)
COOLDOWN_QUOTA_S = 3600.0      # kota/bakiye/haftalık sınır ifadeleri ya da 402
COOLDOWN_AUTH_S = 6 * 3600.0   # 401/403: geçersiz/süresi dolmuş jeton
COOLDOWN_TRANSIENT_S = 20.0    # 5xx / ağ hatası / zaman aşımı
_QUOTA_WORDS = re.compile(r"quota|insufficient|balance|billing|credit|weekly|monthly|usage limit|plan limit|expired|kota|bakiye", re.I)


class _KeySlot:
    def __init__(self, base: str, key: str):
        self.base = base.rstrip("/")
        self.key = key
        self.fp = hashlib.sha256(key.encode("utf-8")).hexdigest()[:6]
        self.cooldown_until = 0.0
        self.calls = 0
        self.errors = 0
        self.tokens = 0
        self.last_error = ""

    def available(self, now: float) -> bool:
        return self.cooldown_until <= now


def _split_entries(raw: str) -> List[str]:
    return [p.strip() for p in re.split(r"[,;\n]+", raw or "") if p.strip()]


class ClaudeAgentService:
    def __init__(self):
        self._lock = threading.Lock()
        self._rr = 0
        self._last_call = 0.0
        self._min_interval = 0.5
        self._model = os.getenv("CLAUDE_MODEL_NAME") or os.getenv("ANTHROPIC_MODEL") or DEFAULT_MODEL
        self._base_url = (os.getenv("CLAUDE_API_BASE") or os.getenv("ANTHROPIC_BASE_URL") or DEFAULT_BASE).rstrip("/")
        self._fallback = os.getenv("CLAUDE_FALLBACK", "1") != "0"
        self.last_provider = "yok"
        self.last_error = ""
        self._slots = self._load_slots()
        if self._slots:
            logger.info(f"[CLAUDE KÖPRÜSÜ] {len(self._slots)} anahtar, model={self._model}, yedek={'AÇIK' if self._fallback else 'KAPALI'}")

    # ---- anahtar havuzu ----
    def _load_slots(self) -> List[_KeySlot]:
        slots: List[_KeySlot] = []
        seen = set()

        def add(base: str, key: str):
            key = (key or "").strip()
            if not key or (base, key) in seen:
                return
            seen.add((base, key))
            slots.append(_KeySlot(base, key))

        add(self._base_url, os.getenv("CLAUDE_API_KEY", ""))
        # Eski adlandırma. Aynı jeton zaten havuzdaysa EKLENMEZ: VPS'te ANTHROPIC_BASE_URL '/v1' eksik (Anthropic SDK biçimi) ve aynı
        # tc_live_ jetonu ikinci yuvada her çağrıda 404 veriyordu (17 Eki ölçümü).
        legacy = (os.getenv("ANTHROPIC_AUTH_TOKEN", "") or "").strip()
        if legacy and legacy not in {s.key for s in slots}:
            add((os.getenv("ANTHROPIC_BASE_URL") or self._base_url).rstrip("/"), legacy)
        for entry in _split_entries(os.getenv("CLAUDE_API_KEYS", "")):
            if "|" in entry:
                b, k = entry.split("|", 1)
                add(b.strip().rstrip("/") or self._base_url, k)
            else:
                add(self._base_url, entry)
        return slots

    # ---- ağ katmanı (testte değiştirilebilir) ----
    def _post(self, base: str, key: str, payload: Dict[str, Any], timeout: float) -> Tuple[int, Dict[str, str], str]:
        req = urllib.request.Request(f"{base}/chat/completions", data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, dict(resp.headers.items()), resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers.items()) if e.headers else {}, (e.read().decode("utf-8", errors="replace") if e.fp else "")

    def _cool(self, slot: _KeySlot, seconds: float, why: str) -> None:
        slot.cooldown_until = time.time() + seconds
        slot.errors += 1
        slot.last_error = why[:160]
        logger.warning(f"[CLAUDE KÖPRÜSÜ] anahtar {slot.fp} {int(seconds)} sn beklemeye alındı: {why[:120]}")

    def _classify(self, slot: _KeySlot, status: int, headers: Dict[str, str], body: str) -> None:
        low = {k.lower(): v for k, v in headers.items()}
        if status == 429:
            ra = low.get("retry-after", "")
            if ra.replace(".", "", 1).isdigit():          # sağlayıcı bekleme süresini açıkça bildirdi: hız sınırı, ona uy
                self._cool(slot, min(max(float(ra), 1.0), COOLDOWN_QUOTA_S), f"429 hız sınırı (Retry-After {ra}): {body}")
            elif _QUOTA_WORDS.search(body or ""):
                self._cool(slot, COOLDOWN_QUOTA_S, f"429 kota/sınır: {body}")
            else:
                self._cool(slot, COOLDOWN_RATE_S, f"429 hız sınırı: {body}")
        elif status == 402:
            self._cool(slot, COOLDOWN_QUOTA_S, f"402 ödeme/bakiye: {body}")
        elif status in (401, 403):
            self._cool(slot, COOLDOWN_AUTH_S, f"{status} yetki: {body}")
        elif status >= 500:
            self._cool(slot, COOLDOWN_TRANSIENT_S, f"{status} sunucu: {body}")
        else:  # 400/404: model/istek sorunu — anahtarın suçu değil; bekletme, yalnız kaydet
            slot.errors += 1
            slot.last_error = f"{status}: {body}"[:160]

    # ---- çekirdek ----
    def _complete(self, messages: List[Dict[str, str]], max_tokens: int, timeout: float = 60.0) -> Optional[str]:
        payload = {"model": self._model, "messages": messages, "max_tokens": max_tokens, "stream": False}
        with self._lock:
            n = len(self._slots)
            start = self._rr
            self._rr = (self._rr + 1) % n if n else 0
        for i in range(n):
            slot = self._slots[(start + i) % n]
            if not slot.available(time.time()):
                continue
            try:
                status, headers, body = self._post(slot.base, slot.key, payload, timeout)
            except Exception as e:  # ağ/zaman aşımı
                self._cool(slot, COOLDOWN_TRANSIENT_S, f"ağ: {type(e).__name__}: {e}")
                continue
            if status == 200:
                try:
                    j = json.loads(body)
                    text = j["choices"][0]["message"]["content"]
                    slot.calls += 1
                    slot.tokens += int((j.get("usage") or {}).get("total_tokens") or 0)
                    self.last_provider = f"claude:{slot.fp}"
                    return text
                except Exception as e:
                    slot.errors += 1
                    slot.last_error = f"yanıt çözülemedi: {e}"[:160]
                    continue
            self._classify(slot, status, headers, body)
        return None

    def _fallback_chat(self, messages: List[Dict[str, str]], max_tokens: int) -> Optional[str]:
        if not self._fallback:
            return None
        try:
            from services.ai.llm_gateway import gemini_chat
            out = gemini_chat(messages, max_tokens=max_tokens)
            self.last_provider = "yedek:gemini"
            return out
        except Exception as e:
            self.last_error = f"yedek de başarısız: {e}"[:160]
            return None

    def chat_messages(self, messages: List[Dict[str, str]], max_tokens: int = 1024) -> str:
        """Mesaj listesiyle çağrı (system/user/assistant). Zincir: Claude anahtar havuzu -> Gemini. Kanıt kartı kuralı eklenir.
        Dönüş: yanıt metni | '[CLAUDE_OFFLINE]' | '[CLAUDE_ERROR] ...'."""
        if not self._slots and not self._fallback:
            return "[CLAUDE_OFFLINE]"
        from services.ai import token_economy as _te      # jeton ekonomisi: önbellek + sayaç (graphify uyarlaması)
        _hit = _te.cache_get(messages, max_tokens)
        if _hit is not None:
            _te.meter(messages, _hit, cached=True)
            return _hit
        elapsed = time.time() - self._last_call
        if elapsed < self._min_interval:
            time.sleep(self._min_interval - elapsed)
        self._last_call = time.time()
        msgs = [dict(m) for m in messages]
        try:
            from services.ai.llm_gateway import with_evidence_rule
            if msgs and msgs[0].get("role") == "system":
                msgs[0]["content"] = with_evidence_rule(msgs[0].get("content"))
            else:
                msgs.insert(0, {"role": "system", "content": with_evidence_rule("")})
        except Exception:
            pass
        out = self._complete(msgs, max_tokens)
        if out is None:
            out = self._fallback_chat(msgs, max_tokens)
        if out is None:
            self.last_provider = "yok"
            _te.meter(msgs, None)
            return "[CLAUDE_ERROR] tüm anahtarlar beklemede/hatalı" + (f" ({self.last_error})" if self.last_error else "")
        _te.cache_put(messages, max_tokens, out)
        _te.meter(msgs, out)
        return out

    def chat(self, user_message: str, system_prompt: Optional[str] = None, max_tokens: int = 1024) -> str:
        messages = ([{"role": "system", "content": system_prompt}] if system_prompt else []) + [{"role": "user", "content": user_message}]
        return self.chat_messages(messages, max_tokens)

    # ---- eski arayüz (agent_router) ----
    def analyze_signal(self, symbol, indicators, regime="UNKNOWN", score=0.0):
        g = lambda k: indicators.get(k, "N/A")
        prompt = (
            "Sembol: " + str(symbol) + "\nRejim: " + str(regime) + "\nSkor: " + str(score) + "\n"
            "RSI:" + str(g("rsi")) + " MACD:" + str(g("macd")) + " Vol:" + str(g("volume_ratio")) + " ADX:" + str(g("adx")) +
            " CMF:" + str(g("cmf")) + " EMA_GC:" + str(g("ema_golden_cross")) + " ATR%:" + str(g("atr_pct")) + " Chg%:" + str(g("change_pct")) + "\n"
            "Yalnızca bu göstergelere dayanarak değerlendir; yatay/hacimsiz/belirsizse WAIT de. YALNIZCA JSON ile yanıt ver:\n"
            '{"action":"BUY|SELL|WAIT","confidence":0-100,"reasoning":"kısaca","tp_suggestion":"3.0","sl_suggestion":"1.5","risk_level":"LOW|MEDIUM|HIGH"}'
        )
        raw = self.chat(user_message=prompt, system_prompt="Sadece JSON dön.", max_tokens=256)
        try:
            m = re.search(r"\{.*\}", raw, re.DOTALL)
            if m:
                return json.loads(m.group())
        except Exception:
            pass
        return {"action": "WAIT", "confidence": 50, "reasoning": "parse hatası", "tp_suggestion": "3.0", "sl_suggestion": "1.5", "risk_level": "MEDIUM"}

    def market_commentary(self, symbols_data):
        lines = [str(s.get("symbol")) + ":" + str(s.get("decision", "?")) + " RSI:" + str(s.get("rsi", 0)) for s in symbols_data[:8]]
        return self.chat(user_message="Aşağıdaki piyasa verilerine bakarak 3 cümlelik Türkçe piyasa yorumu yaz:\n" + "\n".join(lines), max_tokens=300)

    def strategy_advisor(self, trade_history, current_mode):
        wins = [t for t in trade_history if t.get("net_pnl", 0) > 0]
        total = sum(t.get("net_pnl", 0) for t in trade_history)
        wr = (len(wins) / len(trade_history) * 100) if trade_history else 0
        return self.chat(user_message=("Trading performans: " + str(len(trade_history)) + " işlem, Win%" + str(round(wr, 1)) + ", PnL$" + str(round(total, 2)) +
                                       ", Mod:" + current_mode + "\nTürkçe: 1) Performans 2) Önerilen mod 3) Neden"), max_tokens=256)

    def is_ready(self) -> bool:
        return bool(self._slots) or self._fallback

    def status(self) -> Dict[str, Any]:
        now = time.time()
        return {
            "ready": self.is_ready(),
            "model": self._model,
            "base_url": self._base_url,
            "fallback": "gemini" if self._fallback else "kapalı",
            "last_provider": self.last_provider,
            "last_error": self.last_error,
            "keys": [{
                "id": f"k{i + 1}", "fingerprint": s.fp, "host": urlparse(s.base).netloc,
                "state": "hazır" if s.available(now) else f"bekleme ({int(s.cooldown_until - now)} sn)",
                "calls": s.calls, "errors": s.errors, "tokens": s.tokens, "last_error": s.last_error,
            } for i, s in enumerate(self._slots)],
        }


claude_agent = ClaudeAgentService()
