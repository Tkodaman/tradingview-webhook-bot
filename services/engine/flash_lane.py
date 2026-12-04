"""
FLASH YARIŞI — ani hacimli yükselen varlıkların ayrı şeridi (18 Eki 2026)
=========================================================================
Çelişki (ölçüldü, son 5 gün, 731 flash tahta kaydı): router 'yüksekten alınmaz' doktrini gereği flash kayıtlarının %74'ünü 'geç kalmış'
sayıp podyumdan çıkarıyor (yalnız %7'si podyuma uygun); auto_runner'ın FLASH IMPULSE kapısı ise aynı varlıkları ödüllendiriyor. İki kural aynı
varlığa zıt hüküm veriyordu. Flash adaylarının hedef isabeti tahta geneline göre ~4.6 kat (216 örnek %16.2 vs %3.5) ama başabaşın altında
(%35.5) ve bağımsız olay sayısı bilinmiyor -> ana podyum SIRALAMASI kanıta kadar değişmez. Bunun yerine:
  * Flash adayları kendi şeridinde yarışır (sıra: router rank_key, eşitlikte hacim) ve admin'e GEREKÇESİYLE önerilir (neden ana podyumda değil dahil).
  * Gölge arena (darwin_arena_rotation) flash adaylarına garantili yuva verir ve sonucu ayrı etiketle raporlar (kanıt kuralı: n>=30, >=3 gün, deneme barajı).
Bu modül emir vermez, eşik değiştirmez.
Tanım (auto_runner FLASH IMPULSE ile aynı): yeşil mum (1 sa getirisi > 0), hacim >= 1.8x, kurumsal onay (CMF >= 0.04 ya da XR >= 1.10), RSI <= 72, iğne <= %2.5.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, Iterable, List, Optional

VOL_MIN, CMF_MIN, XR_MIN, RSI_MAX, WICK_MAX = 1.8, 0.04, 1.10, 72.0, 2.5
TOP_N = 6
EMIT_COOLDOWN_S = 1800.0          # aynı varlık için öneri en çok 30 dk'da bir
KEEP_SECONDS = 900.0              # şeritten düşen varlık 15 dk içinde dönerse 'ilk görülme' korunur


def _num(row: Dict[str, Any], *keys: str) -> Optional[float]:
    for k in keys:
        v = row.get(k)
        if v is None:
            continue
        try:
            f = float(v)
            if f == f:
                return f
        except (TypeError, ValueError):
            continue
    return None


NOT_FLASH_PHASES = {"PANIC_DUMP", "TRAP_DISTRIBUTION"}


def is_flash_row(row: Dict[str, Any]) -> bool:
    """Canlı matris satırı (volume_ratio, xray_ratio, peak_drawdown_pct, mtf_raw.chg_1h) ya da tahta kaydı (vol, xr, peak_dd, chg_1h).
    Gerekli alan yoksa False (uydurma yok)."""
    if (row.get("momentum_phase") or row.get("phase")) in NOT_FLASH_PHASES:
        return False                 # çöküş paniği / tuzak dağıtımı: hacimli düşüşün tepki mumu flash fırsatı değildir
    vol = _num(row, "volume_ratio", "vol")
    cmf, xr = _num(row, "cmf"), _num(row, "xray_ratio", "xr")
    rsi = _num(row, "rsi")
    wick = _num(row, "peak_drawdown_pct", "peak_dd")
    c1 = _num(row, "chg_1h")
    if c1 is None:
        c1 = _num(row.get("mtf_raw") or {}, "chg_1h")
    if None in (vol, rsi, wick, c1) or (cmf is None and xr is None):
        return False
    return (vol >= VOL_MIN and ((cmf is not None and cmf >= CMF_MIN) or (xr is not None and xr >= XR_MIN))
            and rsi <= RSI_MAX and wick <= WICK_MAX and c1 > 0)


def why_not_podium(row: Dict[str, Any]) -> str:
    """Flash adayının ana podyumda olmama nedeni (satırdaki gerçek bayraklardan)."""
    if row.get("flash_override"):
        return ("klasik kural eliyordu (" + ("geç kalınmış / yükselmiş" if row.get("was_late") else "rütbe/güven barajı")
                + "); flash önceliğiyle podyuma alındı")
    if row.get("podium_eligible") and not row.get("is_late_fomo"):
        return "ana podyuma uygun"
    r = []
    if row.get("regime_chase_enf"):
        r.append("rejim kovalama kapısı (" + ", ".join(str(x) for x in (row.get("regime_chase_why") or [])) + ")")
    if row.get("is_late_fomo"):
        r.append("router 'yükselmiş / geç kalınmış' sayıyor (yüksekten alınmaz kuralı)")
    if row.get("chase_block"):
        r.append("son 1 saatin en güçlü %20'sinde (kovalama filtresi)")
    if row.get("tape_block"):
        r.append("piyasa yönü engeli")
    if (row.get("pfield") or {}).get("veto"):
        r.append("olasılık alanı veto")
    if str(row.get("decision_gate") or "") not in ("", "ALLOW_ENTRY"):
        r.append(f"karar kapısı {row.get('decision_gate')}")
    if not r:
        r.append("rütbe/güven barajı altında")
    return "; ".join(r)


def _key(row: Dict[str, Any]) -> tuple:
    return (-(_num(row, "rank_key", "confidence_score") or 0.0), -(_num(row, "volume_ratio", "vol") or 0.0))


class FlashLane:
    def __init__(self, emit: Any = None):
        self._lock = threading.Lock()
        self._emit = emit
        self.first_seen: Dict[str, float] = {}
        self.last_emit: Dict[str, float] = {}
        self.snapshot: Dict[str, Any] = {"ts": 0.0, "items": []}

    def _say(self, symbol: str, message: str) -> None:
        try:
            if self._emit:
                self._emit("⚡ Flash Önerisi", symbol, message, "SUCCESS")
                return
            from services.engine.bot_thought_stream import bot_thought_stream
            bot_thought_stream.add_throttled("⚡ Flash Önerisi", symbol, message, "SUCCESS", cooldown_sec=300, blink=True)
        except Exception:
            pass

    def update(self, rows: Iterable[Dict[str, Any]], now: Optional[float] = None) -> Dict[str, Any]:
        now = now or time.time()
        cand = [r for r in rows if r.get("market") in (None, "CRYPTO") and str(r.get("symbol") or "").upper().endswith("USDT")
                and not r.get("is_reversal") and str(r.get("decision_gate") or "") != "DATA_BLOCKED" and is_flash_row(r)]
        cand.sort(key=_key)
        items: List[Dict[str, Any]] = []
        with self._lock:
            live = {str(r["symbol"]).upper() for r in cand}
            for s in [s for s, t in self.first_seen.items() if s not in live and now - t > KEEP_SECONDS]:
                self.first_seen.pop(s, None)
            for i, r in enumerate(cand[:TOP_N], 1):
                sym = str(r["symbol"]).upper()
                self.first_seen.setdefault(sym, now)
                it = {"symbol": sym, "lane_rank": i, "price": r.get("price"), "vol": _num(r, "volume_ratio"), "cmf": _num(r, "cmf"),
                      "xr": _num(r, "xray_ratio"), "rsi": _num(r, "rsi"), "wick": _num(r, "peak_drawdown_pct"),
                      "main_rank": r.get("rank_index"), "main_podium": bool(r.get("classic_podium", bool(r.get("podium_eligible")) and not r.get("is_late_fomo"))),
                      "flash_priority": bool(r.get("flash_override")),
                      "why_not_podium": why_not_podium(r), "seen_s": int(now - self.first_seen[sym])}
                items.append(it)
                last = self.last_emit.get(sym)
                if last is None or now - last >= EMIT_COOLDOWN_S:           # ilk görüşte her zaman öner; sonra 30 dk sessiz
                    self.last_emit[sym] = now
                    self._say(sym, recommendation_text(it))
                    if self._emit is None:                                  # üretim yolu (testler gerçek deftere yazmaz)
                        try:
                            from services.engine.signal_ledger import signal_ledger
                            signal_ledger.record("FLASH", sym, r.get("price"), r, now)
                        except Exception:
                            pass
            self.snapshot = {"ts": now, "items": items, "total": len(cand)}
        if self._emit is None:
            try:
                from services.engine.signal_ledger import signal_ledger
                signal_ledger.maybe_resolve_async(now)                      # 3 sa dolan olayları gerçek mumla etiketle (arka plan, 10 dk'da bir)
            except Exception:
                pass
        return self.snapshot

    def get(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self.snapshot)


def recommendation_text(it: Dict[str, Any]) -> str:
    """Admin'e öneri: koşul sayıları + ana podyumda olmama nedeni + ne yapıldığı. Sonuç iddiası yok (kanıt ayrı raporda)."""
    f = lambda v, d=2, sg=False: ("—" if v is None else (f"{v:+.{d}f}" if sg else f"{v:.{d}f}"))
    where = ("ana podyumda" if it["main_podium"] else
             (f"DYL'de flash önceliğiyle podyumda ({it['why_not_podium']})" if it.get("flash_priority") else f"ana podyumda değil: {it['why_not_podium']}"))
    return (f"{it['symbol']}: flash adayı (Flash Yarışı #{it['lane_rank']}) — hacim {f(it['vol'], 1)}x, CMF {f(it['cmf'], 2, True)}, XR {f(it['xr'])}, "
            f"RSI {f(it['rsi'], 0)}, iğne %{f(it['wick'], 1)}. {where}. Gölge arenaya flash etiketiyle alınır; gerçek giriş önerisi için 1-Tık pencerede "
            f"SL/TP ve hükmü görün. Flash'ın kâr kanıtı henüz yok (ölçülüyor).")


def summary_text(snap: Dict[str, Any]) -> str:
    items = snap.get("items") or []
    if not items:
        return ""
    top = ", ".join(f"{i['symbol']} (hacim {i['vol']:.1f}x)" for i in items[:3] if i.get("vol") is not None)
    return f"Flash Yarışı: {snap.get('total', len(items))} aday — {top}"


flash_lane = FlashLane()
