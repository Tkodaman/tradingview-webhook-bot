"""
TEK LLM GEÇİDİ — Claude (darkapi, çok anahtarlı havuz) birincil, Gemini (Pro -> Flash) yedek
============================================================================================
Zincir: services/ai/claude_agent.py (CLAUDE_API_KEY + CLAUDE_API_KEYS; sınır-bilinçli dönüş)  ->  gemini_chat() (bu dosya).
Astra-6/OpenAI vekili kaldırıldı (jeton bitmişti; 17 Eki 2026 kullanıcı kararı).

Bu modül:
  * EVIDENCE_RULE: modele "yalnız verilen bağlamdaki sayıları kullan, yoksa 'veri yok' de" kuralını ekler,
  * gemini_chat(): Gemini REST (urllib; ek bağımlılık yok). Anahtarlar YALNIZ .env: GEMINI_API_KEY, GEMINI_API_KEY_1..9, GEMINI_API_KEYS (virgül).
    Model sırası: GEMINI_MODEL_NAME (varsayılan gemini-pro-latest = Pro) -> GEMINI_FALLBACK_MODEL (varsayılan gemini-flash-latest).
    429/kota -> o (model, anahtar) bir saat, 401/403/404 -> 6 saat, 5xx/ağ -> 20 sn bekler; sıradakine geçilir.
  * gemini_status(): anahtar metni içermeyen durum çıktısı (yalnız kısa parmak izi).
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
from typing import Any, Dict, List, Optional

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_PRO = "gemini-pro-latest"
DEFAULT_FLASH = "gemini-flash-latest"
COOLDOWN_QUOTA_S, COOLDOWN_AUTH_S, COOLDOWN_TRANSIENT_S = 3600.0, 6 * 3600.0, 20.0
THINKING_HEADROOM = 2048          # Pro/Flash 'düşünme' jetonları çıktı sınırından düşer: kısa max_tokens boş yanıt üretmesin

EVIDENCE_RULE = (
    "KANIT KARTI KURALI: Fiyat, yüzde, skor, hacim, isabet ve olasılık gibi her sayıyı YALNIZ bu mesajdaki bağlamdan (karar izi, "
    "sistem gerçekliği, kaçırılan yükselenler, portföy) al. Bağlamda olmayan sayı ya da olay üretme; bilmiyorsan 'veri yok' de. "
    "Emir defteri derinliği, karanlık havuz, takas ve kurumsal alıcı kimliği sisteme BAĞLI DEĞİLDİR; bunları iddia etme. "
    "'Kesin kazanç' deme; öneriyi kanıt düzeyiyle (ölçüldü / tahmin / kanıt yetersiz) birlikte ver."
)


def with_evidence_rule(system_prompt: Optional[str]) -> str:
    sp = (system_prompt or "").rstrip()
    return sp if EVIDENCE_RULE in sp else (sp + "\n\n" + EVIDENCE_RULE).strip()


# ── Gemini ────────────────────────────────────────────────────────────────────────────────────────
_lock = threading.Lock()
_cool: Dict[str, float] = {}          # "model|parmakizi" -> bekleme bitişi
_stats: Dict[str, Any] = {"last_ok": "", "last_error": "", "calls": 0}


def _fp(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:6]


def gemini_keys() -> List[str]:
    keys: List[str] = []
    cand = [os.getenv("GEMINI_API_KEY", "")] + [os.getenv(f"GEMINI_API_KEY_{i}", "") for i in range(1, 10)]
    cand += re.split(r"[,;\s]+", os.getenv("GEMINI_API_KEYS", ""))
    for k in cand:
        k = (k or "").strip()
        if k and k not in keys:
            keys.append(k)
    return keys


def gemini_models() -> List[str]:
    out: List[str] = []
    for m in (os.getenv("GEMINI_MODEL_NAME") or DEFAULT_PRO, os.getenv("GEMINI_FALLBACK_MODEL") or DEFAULT_FLASH):
        if m and m not in out:
            out.append(m)
    return out


def _to_gemini(messages: List[Dict[str, str]], max_tokens: int) -> Dict[str, Any]:
    system = "\n\n".join(m["content"] for m in messages if m.get("role") == "system" and m.get("content"))
    contents = [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m.get("content", "")}]}
                for m in messages if m.get("role") in ("user", "assistant")]
    body: Dict[str, Any] = {"contents": contents, "generationConfig": {"maxOutputTokens": int(max_tokens) + THINKING_HEADROOM}}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    return body


def _post(model: str, key: str, body: Dict[str, Any], timeout: float):
    """(durum, gövde). Testte değiştirilebilir. Anahtar URL'de değil başlıkta (log/proxy'ye sızmaz)."""
    req = urllib.request.Request(f"{GEMINI_BASE}/models/{model}:generateContent", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "x-goog-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def gemini_chat(messages: List[Dict[str, str]], max_tokens: int = 1024, timeout: float = 60.0) -> str:
    """Pro -> Flash, anahtar havuzu. Hepsi başarısızsa RuntimeError (çağıran anlaşılır işaret döndürür)."""
    keys = gemini_keys()
    if not keys:
        raise RuntimeError("Gemini anahtarı yok: .env içinde GEMINI_API_KEY tanımlayın")
    msgs = list(messages)
    if msgs and msgs[0].get("role") == "system":
        msgs[0] = {"role": "system", "content": with_evidence_rule(msgs[0].get("content"))}
    else:
        msgs.insert(0, {"role": "system", "content": with_evidence_rule("")})
    body = _to_gemini(msgs, max_tokens)
    last = "kullanılabilir (model, anahtar) yok"
    for model in gemini_models():
        for key in keys:
            ck, now = f"{model}|{_fp(key)}", time.time()
            if _cool.get(ck, 0.0) > now:
                continue
            try:
                status, raw = _post(model, key, body, timeout)
            except Exception as e:
                with _lock:
                    _cool[ck] = now + COOLDOWN_TRANSIENT_S
                last = f"{model}: ağ {type(e).__name__}"
                continue
            if status == 200:
                try:
                    parts = json.loads(raw)["candidates"][0]["content"]["parts"]
                    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
                    if text.strip():
                        with _lock:
                            _stats.update(last_ok=f"{model}|{_fp(key)}", calls=_stats["calls"] + 1)
                        return text
                    last = f"{model}: boş yanıt"
                except Exception as e:
                    last = f"{model}: yanıt çözülemedi ({type(e).__name__})"
                continue
            wait = COOLDOWN_QUOTA_S if status == 429 else COOLDOWN_AUTH_S if status in (401, 403, 404) else COOLDOWN_TRANSIENT_S
            with _lock:
                _cool[ck] = now + wait
            last = f"{model}: HTTP {status}"
    _stats["last_error"] = last
    raise RuntimeError(f"Gemini zinciri başarısız ({last})")


def llm_chat(messages: List[Dict[str, str]], max_tokens: int = 1024) -> str:
    """Admin-yüzlü sohbetler için tek çağrı: Claude -> Gemini. Yanıt yoksa RuntimeError."""
    from services.ai.claude_agent import claude_agent
    out = claude_agent.chat_messages(messages, max_tokens)
    if not out or str(out).startswith("["):
        raise RuntimeError(str(out) or "LLM yanıt vermedi")
    return out


def gemini_status() -> Dict[str, Any]:
    now = time.time()
    keys = gemini_keys()
    return {"models": gemini_models(), "keys": [
        {"fingerprint": _fp(k), "state": {m: ("bekleme" if _cool.get(f"{m}|{_fp(k)}", 0.0) > now else "hazır") for m in gemini_models()}}
        for k in keys], "last_ok": _stats["last_ok"], "last_error": _stats["last_error"], "calls": _stats["calls"]}
