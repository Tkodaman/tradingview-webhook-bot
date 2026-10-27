"""BOĞA / MEGA BOĞA REJİM BİLDİRİMİ (Telegram) — kullanıcı isteği 27 Eki 2026.

Piyasa rejimi (market_regime_engine: CRYPTO / NASDAQ / BIST ayrı) BOĞA / YUKARI ya da MEGA BOĞA'ya GEÇİP CONFIRM_S boyunca sabit kalırsa
Telegram'a mesaj gider. Gürültü kalkanları:
  * teyit süresi: anlık titreme (BULL<->SIDEWAYS) mesaj üretmez
  * aynı (piyasa, rejim) için COOLDOWN_S bekleme: rejim gidip gelirse spam olmaz
  * yeniden başlatma sonrası ilk teyitli rejim SESSİZ başlangıç sayılır (her restart'ta 'boğa' mesajı gelmez)
Mesaj bir rejim BİLGİSİDİR; tek başına al sinyali değildir (bot amacı: kanıtsız 'al' önerisi yok).
Saf mantık: RegimeAlerter (saat ve gönderici enjekte edilir) -> test edilir.
"""
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from core.logger import logger

ALERT_REGIMES = ("BULL", "MEGA_BULL")
CONFIRM_S = 300.0         # rejim bu kadar süre kesintisiz aynı kalmalı
COOLDOWN_S = 7200.0       # aynı (piyasa, rejim) için iki mesaj arası asgari süre
MARKET_TR = {"CRYPTO": "KRİPTO", "NASDAQ": "NASDAQ", "BIST": "BIST"}
LABEL_TR = {"MEGA_BULL": "MEGA BOĞA", "BULL": "BOĞA / YUKARI", "SIDEWAYS": "YATAY / TESTERE", "BEAR": "AYI / DÜZELTME",
            "CRASH": "ÇÖKÜŞ / PANİK", "POST_CRASH_REBOUND": "ÇÖKÜŞ SONRASI TOPARLANMA"}
EMOJI = {"MEGA_BULL": "🐂🔥", "BULL": "🚀"}


class RegimeAlerter:
    def __init__(self, sender: Optional[Callable[[str], Any]] = None, clock: Callable[[], float] = time.time):
        self._send = sender
        self._clock = clock
        self._lock = threading.Lock()
        self.cand: Dict[str, Dict[str, Any]] = {}       # piyasa -> {"regime", "since"}
        self.confirmed: Dict[str, str] = {}             # piyasa -> son teyitli rejim
        self.last_sent: Dict[str, float] = {}           # "PİYASA|REJİM" -> zaman
        self.sent_count = 0

    def format_message(self, market: str, prev: Optional[str], regime: str, stats: Optional[Dict[str, Any]]) -> str:
        s = stats or {}
        bits = []
        if s.get("avg_rsi") is not None:
            bits.append(f"RSI {s['avg_rsi']:.1f}")
        if s.get("avg_cmf") is not None:
            bits.append(f"CMF {s['avg_cmf']:+.2f}")
        if s.get("avg_vol") is not None:
            bits.append(f"Hacim {s['avg_vol']:.2f}x")
        if s.get("avg_chg") is not None:
            bits.append(f"Değişim %{s['avg_chg']:+.2f}")
        head = f"{EMOJI.get(regime, '📈')} <b>{LABEL_TR.get(regime, regime)}</b> — {MARKET_TR.get(market, market)}"
        lines = [head, f"Önceki rejim: {LABEL_TR.get(prev, prev) if prev else 'bilinmiyor'} → şimdi {LABEL_TR.get(regime, regime)} ({int(CONFIRM_S // 60)} dk teyitli)"]
        if bits:
            lines.append(f"Piyasa ortalaması ({s.get('n', '?')} varlık): " + " | ".join(bits))
        lines.append("ℹ️ Bu bir rejim bilgisidir, tek başına al sinyali değildir.")
        return "\n".join(lines)

    def on_update(self, regimes: Dict[str, str], stats: Optional[Dict[str, Dict[str, Any]]] = None) -> List[str]:
        """Rejim motoru her hesapladığında çağrılır. Gönderilen mesajların listesini döndürür (test için)."""
        now = self._clock()
        out: List[str] = []
        with self._lock:
            for market, regime in (regimes or {}).items():
                c = self.cand.get(market)
                if not c or c["regime"] != regime:
                    self.cand[market] = {"regime": regime, "since": now}      # rejim değişti: teyit sayacı sıfırdan
                    continue
                if now - c["since"] < CONFIRM_S or self.confirmed.get(market) == regime:
                    continue
                prev = self.confirmed.get(market)
                self.confirmed[market] = regime
                if prev is None:
                    continue                                                   # restart sonrası ilk teyit: sessiz başlangıç
                if regime not in ALERT_REGIMES:
                    continue
                key = f"{market}|{regime}"
                if now - self.last_sent.get(key, 0.0) < COOLDOWN_S:
                    continue
                self.last_sent[key] = now
                msg = self.format_message(market, prev, regime, (stats or {}).get(market))
                out.append(msg)
        for msg in out:
            self.sent_count += 1
            self._dispatch(msg)
        return out

    def _dispatch(self, msg: str) -> None:
        def _run():
            try:
                if self._send is not None:
                    self._send(msg)
                else:
                    from services.engine.telegram_notifier import send_telegram_alert
                    send_telegram_alert(msg)
                logger.info("🐂 [REJİM BİLDİRİMİ] Telegram'a gönderildi: " + msg.split("\n")[0].replace("<b>", "").replace("</b>", ""))
            except Exception as e:
                logger.warning(f"[REJİM BİLDİRİMİ] gönderilemedi: {e}")
        threading.Thread(target=_run, daemon=True).start()


regime_alerter = RegimeAlerter()
