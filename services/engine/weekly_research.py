"""
HAFTALIK ARAŞTIRMA ZAMANLAYICISI — her SALI 13:30 (TSİ) çok zaman dilimli geri test hattı otomatik çalışır
==========================================================================================================
Admin: "bu görevi her hafta salı 13:30'da bot otomatik çalıştırsın".

Ne yapar:
  * Salı 13:30 TSİ (İstanbul saati) olduğunda tools/mtf_weekly.py'yi AYRI SÜREÇ ve düşük öncelikle (nice) başlatır:
    gerçek Binance mumları indir -> kısa/uzun örnek araştırması -> muazzam tetik çalışması -> data/research/summary.json.
    Ayrı süreç olduğu için bot olay döngüsünü bloklamaz; en çok 100 dakika sınırı vardır.
  * Sonucu bir önceki haftayla ve mtf_evidence.MEASURED sabitleriyle karşılaştırır; sapma/zayıflama varsa Telegram'da UYARI verir.
  * Aynı hafta ikinci kez çalışmaz (durum dosyası). Bot Salı 13:30'da kapalıydıysa, aynı Salı günü içinde açılınca yakalar.
  * Elle tetikleme: POST /api/engine/weekly-research/run  ·  Durum: GET /api/engine/weekly-research
Uydurma yok: hat başarısız olursa Telegram'a HATA bildirilir; sayı üretilmez.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, Optional
from zoneinfo import ZoneInfo

from core.logger import logger

TZ = ZoneInfo("Europe/Istanbul")
RUN_WEEKDAY = 1                      # 0=Pazartesi ... 1=Salı
RUN_HOUR, RUN_MIN = 13, 30
TIMEOUT_S = 6000                     # 100 dk
POLL_S = 60
LIFT_DRIFT = 0.25                    # ölçülen lift'ten %25'ten fazla sapma uyarı
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _atomic_write(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1, default=float)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_json(path: str, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def week_key(dt: datetime) -> str:
    y, w, _ = dt.isocalendar()
    return f"{y}-W{w:02d}"


def scheduled_time(dt: datetime) -> datetime:
    """Verilen anın bulunduğu haftanın Salı 13:30 (TSİ) zamanı."""
    monday = (dt - timedelta(days=dt.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    return (monday + timedelta(days=RUN_WEEKDAY)).replace(hour=RUN_HOUR, minute=RUN_MIN)


def next_run(now: Optional[datetime] = None) -> datetime:
    now = (now or datetime.now(TZ)).astimezone(TZ)
    st = scheduled_time(now)
    return st if st > now else scheduled_time(now + timedelta(days=7))


def evaluate_drift(summary: Dict[str, Any], measured: Dict[str, Any], prev: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Özet ile kayıtlı ölçüm (MEASURED) ve önceki haftanın karşılaştırması. Dönen: {'warnings': [...], 'notes': [...], 'metrics': {...}}"""
    warns, notes = [], []
    trig = summary.get("trigger") or {}
    t4, t1 = trig.get("with_floor_4h") or {}, trig.get("with_floor_1h") or {}
    m4 = measured.get("lift_4h")
    metrics = {"lift_4h": t4.get("lift"), "lift_4h_ci": t4.get("ci95"), "lift_1h": t1.get("lift"), "lift_1h_ci": t1.get("ci95")}
    if t4.get("lift") is None:
        warns.append("Tetik lift'i hesaplanamadı (yetersiz veri).")
    else:
        lo = (t4.get("ci95") or [None])[0]
        if lo is not None and lo <= 1.0:
            warns.append(f"🎯 TETİK ARTIK ANLAMLI DEĞİL: 4sa lift {t4['lift']} [GA alt sınır {lo} <= 1.0]. Tetik desteği yeniden değerlendirilmeli.")
        elif m4 and abs(t4["lift"] - m4) / m4 > LIFT_DRIFT:
            warns.append(f"Tetik 4sa lift'i ölçülen {m4} değerinden %{abs(t4['lift'] - m4) / m4 * 100:.0f} saptı (şimdi {t4['lift']}).")
        h1, h2 = (trig.get("first_half_4h") or {}).get("lift"), (trig.get("second_half_4h") or {}).get("lift")
        if h1 is not None and h2 is not None and min(h1, h2) < 1.1:
            warns.append(f"Tetik zaman kararlılığı zayıf: yarı örnek lift'leri {h1} / {h2}.")
    # Canlı tasarımın GERÇEK karşılığı (mtf_walkforward: cur / prior / adapt, aynı panel, aynı ölçüt). Araştırmanın ilk 'eşit ağırlıklı katman'
    # varyantı canlıda kullanılmaz; onunla karşılaştırma yanlış alarm üretiyordu (gerçek veride doğrulandı).
    wf = summary.get("walkforward_4h") or {}
    cur, pri, ada = (wf.get("cur") or {}), (wf.get("prior") or {}), (wf.get("adapt") or {})
    metrics["ic_current"], metrics["ic_layered"], metrics["ic_adaptive"] = cur.get("ic"), pri.get("ic"), ada.get("ic")
    metrics["event_lift_current"], metrics["event_lift_layered"] = cur.get("event_lift_top10"), pri.get("event_lift_top10")
    if cur.get("ic") is not None and pri.get("ic") is not None and pri["ic"] <= cur["ic"]:
        warns.append(f"Katmanlı (ön bilgi) skor artık eski skordan iyi değil: IC {pri['ic']} <= {cur['ic']} (aynı panel, +4sa).")
    if cur.get("ic") is not None and ada.get("ic") is not None and ada["ic"] <= cur["ic"]:
        warns.append(f"Uyarlanan ağırlıklar artık eski skordan iyi değil: IC {ada['ic']} <= {cur['ic']}.")
    xr = summary.get("xr_extreme_bucket_24h") or []
    if xr:
        notes.append(f"XR aşırı ucu (>=1.6) 24sa ort {xr[0]['mean']:+.2f}% (yükselen %{xr[0]['up_pct']}).")
    if prev and (prev.get("metrics") or {}).get("lift_4h") and t4.get("lift"):
        d = t4["lift"] - prev["metrics"]["lift_4h"]
        notes.append(f"Geçen haftaya göre tetik 4sa lift {d:+.2f}.")
    return {"warnings": warns, "notes": notes, "metrics": metrics}


def format_report(summary: Dict[str, Any], drift: Dict[str, Any], dur_min: float) -> str:
    esc = lambda x: str(x).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    m = drift["metrics"]
    L = ["🔬 <b>HAFTALIK MTF DOĞRULAMA</b> (Salı 13:30)", f"Süre: {dur_min:.0f} dk • evren: {esc((summary.get('universe') or {}).get('trigger'))}"]
    if m.get("lift_4h") is not None:
        L.append(f"• 🎯 Tetik lift: 1sa {m['lift_1h']} {esc(m['lift_1h_ci'])} • 4sa {m['lift_4h']} {esc(m['lift_4h_ci'])} (1.0 = rastgele)")
    if m.get("ic_current") is not None:
        L.append(f"• Sıralama IC (+4sa, yürüyen-ileri): eski skor {m['ic_current']} • katmanlı {m['ic_layered']} • uyarlanan {m.get('ic_adaptive')}")
    for n in drift["notes"]:
        L.append("• " + esc(n))
    if drift["warnings"]:
        L.append("")
        L.append("⚠️ <b>UYARI</b>")
        for w in drift["warnings"]:
            L.append("• " + esc(w))
    else:
        L.append("✅ Ölçülen üstünlük korunuyor (sapma yok).")
    L.append("<i>Gerçek Binance mumlarıyla hesaplandı; tek rejimli örnek, kâr garantisi değildir.</i>")
    return "\n".join(L)


class WeeklyResearch:
    def __init__(self, data_dir: Optional[str] = None):
        self.data_dir = data_dir or os.path.join(os.getcwd(), "data")
        self.state_file = os.path.join(self.data_dir, "weekly_research_state.json")
        self.out_dir = os.path.join(self.data_dir, "research")
        self.state: Dict[str, Any] = {"last_week": "", "last_status": None, "last_started": None, "last_finished": None, "last_report": None}
        self.state.update(_read_json(self.state_file, {}))
        self.running = False
        # Enjeksiyon noktaları (test + canlı)
        self.send_fn: Optional[Callable[[str], bool]] = None
        self.runner: Optional[Callable[[str], Any]] = None          # async (outdir) -> summary dict

    def _save(self) -> None:
        try:
            _atomic_write(self.state_file, self.state)
        except Exception as e:
            logger.warning(f"[HAFTALIK ARAŞTIRMA] durum yazılamadı: {e}")

    # ------------------------------------------------------------------ zamanlama
    def due(self, now: Optional[datetime] = None) -> bool:
        now = (now or datetime.now(TZ)).astimezone(TZ)
        if self.running or now.weekday() != RUN_WEEKDAY:
            return False
        if now < scheduled_time(now):
            return False
        return self.state.get("last_week") != week_key(now)

    def status(self, now: Optional[datetime] = None) -> Dict[str, Any]:
        now = (now or datetime.now(TZ)).astimezone(TZ)
        nr = next_run(now)
        return {"running": self.running, "next_run_tsi": nr.strftime("%Y-%m-%d %H:%M"), "in_hours": round((nr - now).total_seconds() / 3600, 1),
                "schedule": "Her Salı 13:30 (Europe/Istanbul)", "last_week": self.state.get("last_week"), "last_status": self.state.get("last_status"),
                "last_finished": self.state.get("last_finished"), "last_report": self.state.get("last_report"), "summary_file": os.path.join(self.out_dir, "summary.json")}

    # ------------------------------------------------------------------ çalıştırma
    async def _default_runner(self, outdir: str) -> Dict[str, Any]:
        script = os.path.join(ROOT, "tools", "mtf_weekly.py")
        cmd = [sys.executable, script, outdir]
        if os.name != "nt":
            cmd = ["nice", "-n", "15"] + cmd                         # bot'u yavaşlatmasın
        proc = await asyncio.create_subprocess_exec(*cmd, cwd=ROOT, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=TIMEOUT_S)
        except asyncio.TimeoutError:
            proc.kill()
            return {"status": "ERROR", "error": f"zaman aşımı ({TIMEOUT_S // 60} dk)"}
        summary = _read_json(os.path.join(outdir, "summary.json"), None)
        if not summary:
            tail = (out or b"").decode("utf-8", "ignore")[-400:]
            return {"status": "ERROR", "error": f"özet üretilmedi (çıkış kodu {proc.returncode}): {tail}"}
        return summary

    def _send(self, text: str) -> bool:
        fn = self.send_fn
        if fn is None:
            from services.engine.telegram_notifier import send_telegram_alert
            fn = send_telegram_alert
        return bool(fn(text))

    async def run_once(self, now: Optional[datetime] = None) -> Dict[str, Any]:
        now = (now or datetime.now(TZ)).astimezone(TZ)
        if self.running:
            return {"status": "ALREADY_RUNNING"}
        self.running = True
        t0 = time.time()
        prev_report = dict(self.state.get("last_report") or {}) if self.state.get("last_status") == "OK" else {}
        self.state.update(last_week=week_key(now), last_started=int(t0), last_status="RUNNING")   # çökme/yeniden başlatmada aynı hafta tekrarlanmaz
        self._save()
        try:
            runner = self.runner or self._default_runner
            summary = await runner(self.out_dir)
            dur = (time.time() - t0) / 60.0
            if summary.get("status") != "OK":
                msg = f"🔬 <b>HAFTALIK MTF DOĞRULAMA — HATA</b>\n{str(summary.get('error'))[:500]}\nSayı üretilmedi; bir sonraki Salı yeniden denenecek (elle: POST /api/engine/weekly-research/run)."
                self.state.update(last_status="ERROR", last_finished=int(time.time()), last_report={"error": summary.get("error")})
            else:
                from services.engine.mtf_evidence import MEASURED
                drift = evaluate_drift(summary, MEASURED, prev_report)
                msg = format_report(summary, drift, dur)
                self.state.update(last_status="OK", last_finished=int(time.time()), last_report={"metrics": drift["metrics"], "warnings": drift["warnings"], "ts": int(time.time())})
            ok = await asyncio.get_running_loop().run_in_executor(None, self._send, msg)
            self.state["last_sent"] = bool(ok)
            self._save()
            return {"status": self.state["last_status"], "sent": bool(ok), "message": msg}
        except Exception as e:
            logger.error(f"[HAFTALIK ARAŞTIRMA] hata: {e}")
            self.state.update(last_status="ERROR", last_finished=int(time.time()), last_report={"error": f"{type(e).__name__}: {e}"})
            self._save()
            return {"status": "ERROR", "error": str(e)}
        finally:
            self.running = False

    async def run_loop(self) -> None:
        logger.info("🔬 [HAFTALIK ARAŞTIRMA] zamanlayıcı başladı: her Salı 13:30 (TSİ).")
        while True:
            try:
                if self.due():
                    logger.info("🔬 [HAFTALIK ARAŞTIRMA] zamanı geldi, hat başlatılıyor.")
                    await self.run_once()
            except Exception as e:
                logger.error(f"[HAFTALIK ARAŞTIRMA] döngü hatası: {e}")
            await asyncio.sleep(POLL_S)


weekly_research = WeeklyResearch()
