"""
OTONOM İNİSİYATİF DEFTERİ — motorun podyum DIŞINDAN, kendi kararıyla aldığı kâğıt girişleri (19 Eki 2026)
=========================================================================================================
Kullanıcı kararı: "otonom bot fırsat gördüğü varlığı kendi inisiyatifiyle kâğıt modda alıp satabilsin". Motor yalnız router podyumunu alıyordu;
piyasa düşerken podyum boşalıyor ve motor hiç işlem yapmıyordu. İnisiyatif adayı = podyumda olmayan ama bot sinyali taşıyan
(MUAZZAM veya FLASH) satır; veto (olasılık alanı), çöküş-panik/tuzak fazı, veri bloğu ve giriş izni olmayan satır ALINMAZ.
Her giriş bu deftere yazılır; sonuç (isabet/net) podyum girişlerinden AYRI okunur, kanıt gelmeden hiçbir şeyi terfi ettirmez.
Yalnız kâğıt (motor zaten LIVE'da çalışmaz); gerçek para ve Binance TR girişleri bu modülün kapsamı dışında.
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, List, Optional

PATH = os.path.join("data", "autonomous_initiative.jsonl")
INITIATIVE_PER_MARKET = 2
BAD_PHASES = {"PANIC_DUMP", "TRAP_DISTRIBUTION"}


def _num(v: Any) -> Optional[float]:
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def eligible(row: Dict[str, Any]) -> bool:
    """SAF: podyum dışı, bot sinyali taşıyan, vetosuz ve sağlıklı faz."""
    from services.engine.signal_map import signals_of
    if not isinstance(row, dict) or not row.get("symbol") or row.get("podium_eligible") or row.get("is_reversal"):
        return False
    if row.get("decision_gate") != "ALLOW_ENTRY" or int(row.get("tier") or 0) < 1:
        return False
    if row.get("momentum_phase") in BAD_PHASES:
        return False
    from services.engine.horizon_book import _pf_enforced
    if _pf_enforced(row):               # yalnız zorlanan rejimde (router ile aynı)
        return False
    if row.get("regime_chase_enf"):     # rejim kovalama kapısının dışladığı aday inisiyatifle de girilmez
        return False
    return any(s in ("MUAZZAM", "FLASH") for s in signals_of(row))


def candidates(rows: List[Dict[str, Any]], per_market: int = INITIATIVE_PER_MARKET, scope_fn=None) -> List[Dict[str, Any]]:
    """Market başına en iyi N (önce MUAZZAM, sonra rank_key). scope_fn(symbol, market) -> motor kapsamı (TRY/BIST dışı)."""
    from services.engine.signal_map import signals_of
    by: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows or []:
        if not eligible(r):
            continue
        m = str(r.get("market") or "").upper()
        if scope_fn is not None and not scope_fn(r["symbol"], m):
            continue
        by.setdefault(m, []).append(r)
    out: List[Dict[str, Any]] = []
    for m, lst in by.items():
        lst.sort(key=lambda r: (0 if "MUAZZAM" in signals_of(r) else 1, -(_num(r.get("rank_key")) or 0.0)))
        out.extend(lst[:per_market])
    return out


# ── HAKEM: inisiyatif girişleri, aynı dönemdeki podyum girişlerinden iyi mi? (kullanıcı: "sonuca göre küçült/genişlet") ──
MIN_N, MIN_DAYS = 30, 3
QUOTA = {"DAR": 1, "DENEME": INITIATIVE_PER_MARKET, "GENİŞ": 3}
CACHE_S = 600.0
_cache: Dict[str, Any] = {"ts": 0.0, "st": None}


def _parse_ts(s: Any) -> Optional[float]:
    from datetime import datetime, timezone
    try:
        s = str(s)
        if "UTC" in s:
            dt = datetime.strptime(s.replace(" UTC", ""), "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
        else:
            dt = datetime.fromisoformat(s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


def _read_ledger(path: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return out


def _welch(a: List[float], b: List[float]) -> Optional[float]:
    import statistics
    if len(a) < 3 or len(b) < 3:
        return None
    se = (statistics.variance(a) / len(a) + statistics.variance(b) / len(b)) ** 0.5
    return (statistics.fmean(a) - statistics.fmean(b)) / se if se > 0 else None


def evaluate(history: List[Dict[str, Any]], ledger: List[Dict[str, Any]]) -> Dict[str, Any]:
    """SAF: kâğıt kapanışlar (kısmi kâr kilidi hariç). İnisiyatif = deftere yazılan girişle eşleşen (aynı sembol, defter zamanı açılıştan 0-300 sn sonra);
    karşılaştırma grubu = deftere ilk girişten SONRA açılan diğer otonom kâğıt işlemler (aynı dönem). Küme = sembol-gün; Welch t; deneme barajı 2."""
    import statistics
    from services.engine.trial_bar import required_t
    led: Dict[str, List[float]] = {}
    for e in ledger:
        led.setdefault(str(e.get("symbol")), []).append(float(e.get("ts") or 0.0))
    t0 = min((float(e.get("ts") or 0.0) for e in ledger), default=None)
    ini: Dict[Any, List[float]] = {}
    pod: Dict[Any, List[float]] = {}
    for t in history or []:
        try:
            if t.get("is_shadow") or str(t.get("trade_mode", "PAPER")).upper() != "PAPER" or t.get("reason") == "PARTIAL_TP_LOCK":
                continue
            sym = str(t.get("symbol"))
            if sym.upper().endswith("TRY") or "_TRY" in sym.upper():
                continue
            cost = float(t["entry_price"]) * float(t["quantity"])
            if cost <= 0:
                continue
            net = 100.0 * float(t["net_pnl"]) / cost
            ot = _parse_ts(t.get("opened_at"))
            if ot is None or t0 is None or ot < t0 - 300:
                continue
            day = int(ot // 86400)
            hit = any(0.0 <= lt - ot <= 300.0 for lt in led.get(sym, []))
            (ini if hit else pod).setdefault((sym, day), []).append(net)
        except (KeyError, TypeError, ValueError):
            continue
    ci = [statistics.fmean(v) for v in ini.values()]
    cp = [statistics.fmean(v) for v in pod.values()]
    days = len({k[1] for k in ini})
    t = _welch(ci, cp)
    need = required_t(2)
    out = {"ini_clusters": len(ci), "ini_n": sum(len(v) for v in ini.values()), "pod_clusters": len(cp), "pod_n": sum(len(v) for v in pod.values()),
           "ini_net": round(statistics.fmean(x for v in ini.values() for x in v), 3) if ini else None,
           "pod_net": round(statistics.fmean(x for v in pod.values() for x in v), 3) if pod else None,
           "days": days, "t": None if t is None else round(t, 2), "need_t": need}
    n_ini = out["ini_n"]
    if n_ini < MIN_N or days < MIN_DAYS or t is None:
        out["mode"], out["why"] = "DENEME", f"kanıt birikiyor (inisiyatif n={n_ini}/{MIN_N}, gün {days}/{MIN_DAYS})"
    elif t <= -need:
        out["mode"], out["why"] = "DAR", f"inisiyatif girişleri podyumdan anlamlı kötü (t={t:.2f} <= -{need}): market başına 1"
    elif t >= need:
        out["mode"], out["why"] = "GENİŞ", f"inisiyatif girişleri podyumdan anlamlı iyi (t={t:.2f} >= {need}): market başına 3"
    else:
        out["mode"], out["why"] = "DENEME", f"fark anlamsız (t={t:.2f}): deneme sürüyor"
    out["per_market"] = QUOTA[out["mode"]]
    return out


def status(history: List[Dict[str, Any]], path: str = PATH, now: Optional[float] = None) -> Dict[str, Any]:
    now = time.time() if now is None else now
    forced = os.getenv("INITIATIVE_MODE", "auto").strip().upper()
    if _cache["st"] is None or now - _cache["ts"] > CACHE_S:
        _cache["st"], _cache["ts"] = evaluate(history, _read_ledger(path)), now
    st = dict(_cache["st"])
    if forced in QUOTA:
        st["mode"], st["per_market"], st["why"] = forced, QUOTA[forced], f"elle ayar (INITIATIVE_MODE={forced})"
    return st


def note_entry(row: Dict[str, Any], price: float, path: str = PATH) -> None:
    """Girişi deftere yaz (test modunda gerçek dosyaya yazmaz). Hata ticaret hattını etkilemez."""
    if os.getenv("FEED_HEALTH_NO_THREAD") == "1" and path == PATH:
        return
    try:
        from services.engine.signal_map import signals_of
        rec = {"ts": round(time.time(), 1), "symbol": row.get("symbol"), "market": row.get("market"), "price": price,
               "signals": signals_of(row), "rank": row.get("rank_index"), "rank_key": row.get("rank_key"),
               "phase": row.get("momentum_phase"), "runway_real": row.get("runway_real"), "rsi": row.get("rsi")}
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass
