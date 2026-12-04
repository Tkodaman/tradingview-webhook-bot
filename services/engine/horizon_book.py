"""
UFUKLU OTONOM DEFTER — Binance global kripto + Alpaca NASDAQ, YALNIZ KÂĞIT (23 Eki 2026)
=========================================================================================
Kullanıcı kararı: "muazzam fırsat bulunduğunda tam otonom al-sat; günlük, haftalık, aylık dinamik SL/TP ve dinamik trailing".
Kapsam: BinanceTR ve BIST DIŞI. Gerçek para yok; eski pozisyon yöneticisine (live_stream) DOKUNMAZ — arena gibi kendi kendine yeten ayrı defter,
böylece çıkış kuralları örtüşmez ve sonuç ufuk bazında temiz ölçülür (data/horizon_book.json + kırpılmayan horizon_book_closed.jsonl).

Neden uzun ufuk: gidiş-dönüş maliyet sabittir (kripto %0,4); %2'lik hedefte maliyet payı %20, %10'luk hedefte %4. 23 Eki denetiminde kısa ufuklu
(180 dk) girişlerin brüt getirisi bile negatifti; uzun ufuk yapısal bir şans, KÂR KANITI DEĞİL. Hüküm ancak n>=30, >=3 gün ve deneme barajıyla.
Seviyeler günlük mumların ATR'sinden: GÜNLÜK = 1,2 x ATR_gün; HAFTALIK = 0,9 x (ATR_gün x √5 x 0,8); AYLIK = 0,9 x (ATR_gün x √21 x 0,7).
Dinamik çıkış (yalnız sıkılaşır, asla gevşemez): başabaş çekme, ilerleyen iz sürücü, hedefe yaklaşınca TP uzatma + iz sıkılaştırma, ATR değişince sıkılaştırma.
Veri yoksa işlem yok (uydurma seviye yok).
"""
from __future__ import annotations

import json
import math
import os
import statistics
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

HORIZONS = ("DAILY", "WEEKLY", "MONTHLY")
HOLD_S = {"DAILY": 24 * 3600.0, "WEEKLY": 7 * 86400.0, "MONTHLY": 30 * 86400.0}
RR = {"DAILY": 2.0, "WEEKLY": 2.2, "MONTHLY": 2.5}
TRAIL_F = {"DAILY": 0.8, "WEEKLY": 0.7, "MONTHLY": 0.6}
SL_BOUNDS = {"DAILY": (0.8, 4.0), "WEEKLY": (2.0, 8.0), "MONTHLY": (4.0, 15.0)}
MIN_NET_RR = 1.5
MAX_OPEN_PER_MARKET = 3
MAX_OPEN_TOTAL = 6
LOSS_COOLDOWN_S = 6 * 3600.0
PAUSE_AFTER_LOSSES, PAUSE_S = 4, 3 * 3600.0
MAX_TP_EXT = 3
ATR_REFRESH_S = 3600.0
GAP_CAP_PCT = 1.0
BAD_PHASES = {"PANIC_DUMP", "TRAP_DISTRIBUTION"}
LATE_PHASE = "LATE_MOMENTUM"                 # 23 Eki Ar-Ge (9 gün, 634 küme): alfa -0,147, t -4,3, 7/9 gün negatif -> kanıtlı ELEME
# Ulaşılabilirlik (ATR%, hacim oranı) PAZARA göre: kripto eşiği 16 Eki ceza ölçümünde haklı çıktı (kanıtlı). NASDAQ hacim oranı başka ölçekte
# (canlı medyan 0,15: gün içi kısmi hacim) -> kripto eşiği NASDAQ'ı fiilen kapatıyordu; eski motorun kâğıt eşiği 0,30 (kanıtsız, yalnız tutarlılık).
REACH = {"CRYPTO": (0.5, 0.8), "NASDAQ": (0.3, 0.3)}
DYL_TOP_N = 3
# Botun kendi olgunlaşma sırası: hazır (podyum + sıra kalıcılığı) > podyum > MUAZZAM/FLASH > DYL üst sırası (kullanıcı isteği; kanıtı zayıf:
# 180 dk ölçümde sıra 1-4 en kötüydü -> ayrı katman olarak ölçülür, KANIT- olursa savunmacı evrim otomatik kapatır).
TIERS = ("GİRİŞE_HAZIR", "PODYUM", "SİNYAL", "DYL_ÜST")
VERDICT_MIN_CLUSTERS, VERDICT_MIN_DAYS = 30, 3
COST_DEFAULT = {"CRYPTO": 0.4, "NASDAQ": 0.1}
_lock = threading.RLock()


def _f(v: Any, d: float = 0.0) -> float:
    try:
        x = float(v)
        return x if x == x else d
    except (TypeError, ValueError):
        return d


def _clip(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def stats_from_bars(highs: List[float], lows: List[float], closes: List[float]) -> Optional[Dict[str, float]]:
    """SAF: günlük mumlardan ATR% (14 gün, gerçek aralık) ve 30 günlük aralık%. Yetersiz/bozuk veri = None."""
    n = len(closes)
    if n < 15 or len(highs) != n or len(lows) != n or min(closes) <= 0:
        return None
    trs = []
    for i in range(1, n):
        tr = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        trs.append(tr / closes[i] * 100.0)
    atr = statistics.fmean(trs[-14:])
    if atr <= 0 or atr > 40.0:               # bozuk ölçek: işlem yok
        return None
    rng = (max(highs[-30:]) - min(lows[-30:])) / closes[-1] * 100.0
    return {"atr_d": round(atr, 3), "month_range": round(rng, 2)}


def plan_levels(atr_d: float, cost: float, month_range: Optional[float] = None) -> Dict[str, Dict[str, float]]:
    """SAF: ufuk -> {sl_pct, tp_pct, trail_arm_pct, trail_pct, hold_h}. TP brüt hedeftir (maliyet dahil); net R:R >= MIN_NET_RR zorlanır."""
    base = {"DAILY": atr_d * 1.2, "WEEKLY": atr_d * math.sqrt(5) * 0.8 * 0.9, "MONTHLY": atr_d * math.sqrt(21) * 0.7 * 0.9}
    out: Dict[str, Dict[str, float]] = {}
    for h in HORIZONS:
        lo, hi = SL_BOUNDS[h]
        sl = _clip(base[h], lo, hi)
        if h == "MONTHLY" and month_range:
            sl = min(sl, max(lo, month_range * 0.5))
        tp = max(RR[h] * sl, MIN_NET_RR * (sl + cost) + cost)
        out[h] = {"sl_pct": round(sl, 3), "tp_pct": round(tp, 3), "trail_arm_pct": round(sl, 3),
                  "trail_pct": round(max(0.3, TRAIL_F[h] * sl), 3), "hold_h": round(HOLD_S[h] / 3600.0, 1)}
    return out


def choose_horizon(plans: Dict[str, Dict[str, float]], runway: Optional[float]) -> str:
    """SAF: önündeki GERÇEK yol (direnç/yol %) hangi ufkun TP'sinin %80'ini taşıyorsa en uzun o; ölçülmemişse GÜNLÜK (uydurma yol yok)."""
    if runway is None or runway <= 0:
        return "DAILY"
    pick = "DAILY"
    for h in HORIZONS:
        if h in plans and plans[h]["tp_pct"] * 0.8 <= runway:
            pick = h
    return pick


def _atomic_write(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
    os.replace(tmp, path)


def default_bars_fn(symbol: str, market: str) -> Optional[Dict[str, List[float]]]:
    try:
        from services.broker.market_data_fetcher import data_fetcher
        df = data_fetcher.get_ohlcv(symbol, "CRYPTO" if market == "CRYPTO" else "NASDAQ", "1d", 60)
        if df is None or len(df) < 15:
            return None
        return {"h": [float(x) for x in df["high"]], "l": [float(x) for x in df["low"]], "c": [float(x) for x in df["close"]]}
    except Exception:
        return None


def default_open_fn(symbol: str, market: str) -> bool:
    """Kripto 7/24; NASDAQ yalnız normal ABD seansı (ön/sonra seansta fiyat donuk)."""
    if market == "CRYPTO":
        return True
    try:
        from services.risk_engine.market_hours import market_hours_validator as _m
        ok, _msg, info = _m.is_market_open(symbol)
        return bool(ok) and str((info or {}).get("session", "REGULAR")) == "REGULAR"
    except Exception:
        return False


def _g(row: Dict[str, Any], *keys: str) -> Any:
    for k in keys:
        if k in row and row[k] is not None:
            return row[k]
    return None


def _be_min(p: Dict[str, Any]) -> float:
    """Pozisyonun başabaş tabanı (%), bir kez hesaplanıp pozisyonda saklanır (dynamic_exit.be_floor: kripto >= %2)."""
    v = p.get("be_min")
    if v is None:
        try:
            from services.risk_engine.dynamic_exit import be_floor
            v = float(be_floor(p.get("symbol", ""), p.get("market", "CRYPTO"), float(p.get("entry") or 0)))
        except Exception:
            v = 2.0 if str(p.get("market", "CRYPTO")).upper() == "CRYPTO" else 0.0
        p["be_min"] = v
    return float(v)


def _pf_enforced(row: Dict[str, Any]) -> bool:
    """Olasılık alanı vetosu zorlanıyor mu: router satırı -> behavior_atlas.enforced (yalnız VETO_REGIMES); tahta satırı -> pf_enf,
    eski tahta kaydında (pf_enf yok) eski davranış (pf_veto)."""
    pf = row.get("pfield")
    if isinstance(pf, dict):
        try:
            from services.engine.behavior_atlas import enforced
            return bool(enforced(pf))
        except Exception:
            return bool(pf.get("veto"))
    if "pf_enf" in row:
        return bool(row.get("pf_enf"))
    return bool(row.get("pf_veto"))


def maturity(row: Dict[str, Any], require_gate: bool = True) -> Optional[Tuple[str, List[str]]]:
    """SAF — TEK HUNİ (otonom yürütücü ve Darwin turnuvası aynı tanımı kullanır). Router satırı (matrix) ya da tahta anlık satırı (board) okur.
    Sert kapılar: giriş izni, rütbe>=1, olasılık vetosu yok, çöküş/tuzak/GEÇ MOMENTUM fazı değil, geç kalınmış/ince değil, ulaşılabilir (ATR, hacim).
    Olgunluk: GİRİŞE_HAZIR (podyum + sıra kalıcılığı) > PODYUM (klasik) > SİNYAL (MUAZZAM/FLASH). Hiçbiri değilse None."""
    from services.engine.signal_map import signals_of
    if not isinstance(row, dict) or not row.get("symbol") or row.get("is_reversal"):
        return None
    if require_gate and row.get("decision_gate") != "ALLOW_ENTRY":
        return None
    if int(_f(row.get("tier"), 0)) < 1:
        return None
    if _pf_enforced(row):        # olasılık alanı vetosu yalnız router'ın zorladığı (kanıtlı) rejimde (konsey R3-K1)
        return None
    if row.get("regime_chase_enf") or row.get("rchase_enf"):   # rejim kovalama kapısı (MEGA_BULL: RSI>55 / geç) -> hiçbir katmandan girilmez
        return None
    phase = _g(row, "momentum_phase", "phase")
    if phase in BAD_PHASES or phase == LATE_PHASE:
        return None
    if _g(row, "is_late_fomo", "late") or row.get("thin"):
        return None
    mkt = str(row.get("market") or ("CRYPTO" if str(row.get("symbol", "")).endswith("USDT") else "NASDAQ")).upper()
    r_atr, r_vol = REACH.get(mkt, REACH["CRYPTO"])
    if _f(_g(row, "atr_pct"), 0.0) < r_atr or _f(_g(row, "volume_ratio", "vol"), 0.0) < r_vol:
        return None
    tags = [x for x in signals_of(row) if x in ("MUAZZAM", "FLASH")]
    pod = bool(row.get("classic_podium")) if "classic_podium" in row else bool(_g(row, "podium_eligible", "podium"))
    if pod and row.get("entry_ready"):
        return "GİRİŞE_HAZIR", tags
    if pod:
        return "PODYUM", tags
    if tags:
        return "SİNYAL", tags
    if _f(_g(row, "rank_index", "rank"), 9999.0) <= DYL_TOP_N:
        return "DYL_ÜST", tags
    return None


def funnel(rows: List[Dict[str, Any]], scope_fn: Optional[Callable[[str, str], bool]] = None,
           require_gate: bool = True) -> List[Tuple[Dict[str, Any], str, List[str]]]:
    """SAF: olgunluk katmanı, sonra DYL sırası (rank_index). Döner: (satır, katman, sinyaller)."""
    out = []
    for r in rows or []:
        mt = maturity(r, require_gate)
        if not mt:
            continue
        m = str(r.get("market") or ("CRYPTO" if str(r.get("symbol", "")).endswith("USDT") else "")).upper()
        if scope_fn is not None and not scope_fn(r["symbol"], m):
            continue
        out.append((r, mt[0], mt[1]))
    out.sort(key=lambda x: (TIERS.index(x[1]), _f(_g(x[0], "rank_index", "rank"), 9999.0)))
    return out


def default_cap_fn(market: str) -> int:
    """Senaryo oyun kitabı (çöküş/ayıda defans) kâğıt yuvasını da sınırlar: çöküş 1, ayı 1, yatay 2, boğa 3."""
    try:
        from services.engine.scenario_playbook import scenario_playbook, slot_cap
        return slot_cap(scenario_playbook.scenario(market), MAX_OPEN_PER_MARKET)
    except Exception:
        return MAX_OPEN_PER_MARKET


def cluster_verdict(rows: List[Dict[str, Any]], trials: int) -> Dict[str, Any]:
    """SAF: net getirinin sembol-gün kümeli ortalaması/t'si ve hükmü (KANIT+/KANIT-/FARKSIZ/YETERSIZ)."""
    from services.engine.trial_bar import required_t
    cl: Dict[Tuple[str, int], List[float]] = {}
    for r in rows:
        cl.setdefault((r["symbol"], int(_f(r.get("opened_ts")) // 86400)), []).append(_f(r.get("net_pct")))
    cm = [statistics.fmean(v) for v in cl.values()]
    days = len({k[1] for k in cl})
    t = None
    if len(cm) >= 3 and statistics.pstdev(cm) > 1e-12:
        t = statistics.fmean(cm) / (statistics.stdev(cm) / math.sqrt(len(cm)))
    req = required_t(trials)
    v = "YETERSIZ"
    if len(cm) >= VERDICT_MIN_CLUSTERS and days >= VERDICT_MIN_DAYS and t is not None:
        v = "KANIT+" if t >= req else ("KANIT-" if t <= -req else "FARKSIZ")
    return {"n": len(rows), "clusters": len(cm), "days": days, "mean_net": round(statistics.fmean(cm), 3) if cm else None,
            "t": None if t is None else round(t, 2), "required_t": req, "verdict": v}


class HorizonBook:
    def __init__(self, data_dir: Optional[str] = None, bars_fn: Callable = default_bars_fn, open_fn: Callable = default_open_fn,
                 cap_fn: Callable = default_cap_fn):
        self.dir = data_dir or os.path.join(os.getcwd(), "data")
        self.path = os.path.join(self.dir, "horizon_book.json")
        self.log = os.path.join(self.dir, "horizon_book_closed.jsonl")
        self.bars_fn, self.open_fn, self.cap_fn = bars_fn, open_fn, cap_fn
        self.open: List[Dict[str, Any]] = []
        self.closed: List[Dict[str, Any]] = []
        self.state: Dict[str, Any] = {"cooldown": {}, "pause_until": 0.0}
        try:
            with open(self.path, encoding="utf-8") as fh:
                d = json.load(fh)
            self.open, self.closed = d.get("open", []), d.get("closed", [])[-400:]
            self.state.update(d.get("state", {}))
        except (OSError, ValueError):
            pass

    def _save(self) -> None:
        _atomic_write(self.path, {"open": self.open, "closed": self.closed[-400:], "state": self.state})

    # ------------------------------------------------------------------ giriş
    def consider(self, rows: List[Dict[str, Any]], ticks: Dict[str, Any], now: Optional[float] = None,
                 scope_fn: Optional[Callable[[str, str], bool]] = None) -> List[Dict[str, Any]]:
        now = now or time.time()
        opened: List[Dict[str, Any]] = []
        with _lock:
            if now < _f(self.state.get("pause_until")) or len(self.open) >= MAX_OPEN_TOTAL:
                return opened
            have = {p["symbol"] for p in self.open}
            ev = self.evolution()
            banned_tiers, banned_h = set(ev["disabled_tiers"]), set(ev["disabled_horizons"])
            caps: Dict[str, int] = {}
            for r, tier, tags in funnel(rows, scope_fn):
                m = str(r.get("market") or "").upper()
                if m not in ("CRYPTO", "NASDAQ") or r["symbol"] in have or tier in banned_tiers:
                    continue
                if now < _f(self.state["cooldown"].get(r["symbol"])):
                    continue
                if m not in caps:
                    caps[m] = min(MAX_OPEN_PER_MARKET, int(self.cap_fn(m)))
                if len(self.open) >= MAX_OPEN_TOTAL or sum(1 for p in self.open if p["market"] == m) >= caps[m]:
                    continue
                if not self.open_fn(r["symbol"], m):
                    continue
                t = ticks.get(r["symbol"]) if isinstance(ticks, dict) else None
                px = _f((t or {}).get("price")) or _f(r.get("price"))
                bars = self.bars_fn(r["symbol"], m)
                st = stats_from_bars(bars["h"], bars["l"], bars["c"]) if bars else None
                if px <= 0 or not st:
                    continue                                          # fiyat/günlük veri yok: işlem yok
                cost = COST_DEFAULT.get(m, 0.4)
                try:
                    from core.markets import get_profile
                    cost = float(get_profile(m).round_trip_cost_pct)
                except Exception:
                    pass
                plans = plan_levels(st["atr_d"], cost, st["month_range"])
                runway = None
                for k in ("runway_real", "real_runway"):
                    if r.get(k) is not None:
                        runway = _f(r.get(k), 0.0)
                        break
                hz = choose_horizon({h: v for h, v in plans.items() if h not in banned_h} or plans, runway)
                if hz in banned_h:
                    continue
                pl = plans[hz]
                pos = {"id": f"HB-{int(now)}-{r['symbol']}", "symbol": r["symbol"], "market": m, "signals": tags, "horizon": hz, "tier": tier,
                       "rank_index": r.get("rank_index"), "phase": _g(r, "momentum_phase", "phase"), "atr_pct": _g(r, "atr_pct"),
                       "vol": _g(r, "volume_ratio", "vol"), "chg_1h": _g(r, "chg_1h"),
                       "entry": px, "opened_ts": now, "peak": px, "trough": px, "sl0": pl["sl_pct"], "tp0": pl["tp_pct"],
                       "tp_pct": pl["tp_pct"], "stop_pct": -pl["sl_pct"], "trail_arm_pct": pl["trail_arm_pct"],
                       "trail_pct": pl["trail_pct"], "hold_s": HOLD_S[hz], "be_done": False, "armed": False, "tp_ext": 0,
                       "cost": cost, "atr_d": st["atr_d"], "atr_ts": now, "plans": plans, "runway": runway,
                       "regime": str(r.get("regime") or ""), "last_px": px}
                self.open.append(pos)
                opened.append(pos)
                have.add(r["symbol"])
            if opened:
                self._save()
        return opened

    # ------------------------------------------------------------------ takip (dinamik SL/TP/trailing)
    def _refresh_atr(self, p: Dict[str, Any], now: float) -> None:
        """ATR değişince YALNIZ sıkılaştır: iz mesafesi yeni plana göre küçülebilir, asla büyümez."""
        if now - _f(p.get("atr_ts")) < ATR_REFRESH_S:
            return
        p["atr_ts"] = now
        bars = self.bars_fn(p["symbol"], p["market"])
        st = stats_from_bars(bars["h"], bars["l"], bars["c"]) if bars else None
        if not st:
            return
        new = plan_levels(st["atr_d"], p["cost"], st["month_range"])[p["horizon"]]
        if new["trail_pct"] < p["trail_pct"]:
            p["trail_pct"] = new["trail_pct"]
        p["atr_d"] = st["atr_d"]

    def step(self, ticks: Dict[str, Any], now: Optional[float] = None) -> List[Dict[str, Any]]:
        now = now or time.time()
        done: List[Dict[str, Any]] = []
        with _lock:
            still = []
            for p in self.open:
                t = ticks.get(p["symbol"]) if isinstance(ticks, dict) else None
                px = _f((t or {}).get("price"))
                age = now - p["opened_ts"]
                outcome, fill = None, None
                if px > 0:
                    e = p["entry"]
                    p["last_px"] = px
                    p["peak"], p["trough"] = max(p["peak"], px), min(p["trough"], px)
                    pnl = (px / e - 1.0) * 100.0
                    peak_pnl = (p["peak"] / e - 1.0) * 100.0
                    try:
                        self._refresh_atr(p, now)
                    except Exception:
                        pass
                    if not p["be_done"] and peak_pnl >= max(0.5 * p["sl0"], _be_min(p)):   # başabaş: kullanıcı kuralı '+%2 görmeden başabaş yok' (be_floor)
                        p["stop_pct"] = max(p["stop_pct"], p["cost"] + 0.05)
                        p["be_done"] = True
                    if peak_pnl >= p["trail_arm_pct"]:                             # ilerleyen iz sürücü (yalnız yukarı)
                        p["armed"] = True
                        _cand = peak_pnl - p["trail_pct"]
                        if peak_pnl < _be_min(p):                                  # taban görülmeden stop girişe/üstüne çıkamaz
                            _cand = min(_cand, -0.05)
                        p["stop_pct"] = max(p["stop_pct"], _cand)
                    if pnl >= p["tp_pct"]:
                        outcome = "TP"
                    elif pnl <= p["stop_pct"]:
                        outcome = "TRAIL_STOP" if p["armed"] else ("BE_STOP" if p["be_done"] else "SL")
                        fill = max(pnl, p["stop_pct"] - max(GAP_CAP_PCT, 0.5 * p["sl0"]))   # tek tik boşluğunda dolum tavanı
                    elif pnl >= 0.9 * p["tp_pct"] and p["tp_ext"] < MAX_TP_EXT:   # hedefe yaklaşınca TP uzat + iz sıkılaştır
                        p["tp_pct"] = round(p["tp_pct"] + 0.5 * p["sl0"], 3)
                        p["trail_pct"] = round(max(0.3, p["trail_pct"] * 0.8), 3)
                        p["tp_ext"] += 1
                    elif age >= p["hold_s"]:
                        outcome = "TIMEOUT"
                elif age >= p["hold_s"] + 1800:
                    outcome = "NO_DATA"
                if outcome:
                    done.append(self._close(p, px, outcome, fill, now))
                else:
                    still.append(p)
            self.open = still
            if done:
                self.closed.extend(done)
                try:
                    os.makedirs(self.dir, exist_ok=True)
                    with open(self.log, "a", encoding="utf-8") as fh:
                        for d in done:
                            fh.write(json.dumps(d, ensure_ascii=False) + "\n")
                except OSError:
                    pass
                streak = 0
                for d in reversed(self.closed):
                    if d["outcome"] != "NO_DATA" and d["net_pct"] < 0:
                        streak += 1
                    elif d["outcome"] != "NO_DATA":
                        break
                if streak >= PAUSE_AFTER_LOSSES:
                    self.state["pause_until"] = now + PAUSE_S
            if done or self.open:
                self._save()
        return done

    def _close(self, p: Dict[str, Any], px: float, outcome: str, fill: Optional[float], now: float) -> Dict[str, Any]:
        e = p["entry"]
        pnl = fill if fill is not None else ((px / e - 1.0) * 100.0 if px > 0 else 0.0)
        net = pnl - p["cost"]
        row = dict(p)
        row.pop("plans", None)
        row.update({"closed_ts": now, "outcome": outcome, "pnl_pct": round(pnl, 3), "net_pct": round(net, 3),
                    "mfe_pct": round((p["peak"] / e - 1.0) * 100.0, 3), "mae_pct": round((p["trough"] / e - 1.0) * 100.0, 3),
                    "held_h": round((now - p["opened_ts"]) / 3600.0, 2)})
        if outcome != "NO_DATA" and now - p["opened_ts"] > p.get("hold_s", 0) + 1800:
            row["stale"] = True            # kesinti sonrası ilk tikte kapandı: karneye/evrime girmez (konsey R3-K3)
        if net < 0 and outcome != "NO_DATA":
            self.state["cooldown"][p["symbol"]] = now + LOSS_COOLDOWN_S
        return row

    # ------------------------------------------------------------------ savunmacı evrim (Darwin kuralı: defansa anında, atağa kanıtla)
    def _all_closed(self) -> List[Dict[str, Any]]:
        try:
            with open(self.log, encoding="utf-8") as fh:
                rows = [json.loads(x) for x in fh if x.strip()]
            return rows or list(self.closed)
        except (OSError, ValueError):
            return list(self.closed)

    def evolution(self) -> Dict[str, Any]:
        """Ufuk ve olgunluk katmanı başına kümeli karne. KANIT- (>=30 küme, >=3 gün, t <= -baraj) olan ufuk/katman OTOMATİK kapanır;
        KANIT+ hiçbir şeyi otomatik genişletmez (kullanıcı kararı). Önbellek 10 dk."""
        now = time.time()
        c = self.state.get("_evo_cache")
        if c and now - _f(c.get("ts")) < 600:
            return c["ev"]
        rows = [r for r in self._all_closed() if r.get("outcome") != "NO_DATA" and not r.get("stale")]
        trials = len(HORIZONS) + len(TIERS)
        by_h = {h: cluster_verdict([r for r in rows if r.get("horizon") == h], trials) for h in HORIZONS}
        by_t = {t: cluster_verdict([r for r in rows if r.get("tier") == t], trials) for t in TIERS}
        ev = {"by_horizon": by_h, "by_tier": by_t, "overall": cluster_verdict(rows, 1),
              "disabled_horizons": [h for h, v in by_h.items() if v["verdict"] == "KANIT-"],
              "disabled_tiers": [t for t, v in by_t.items() if v["verdict"] == "KANIT-"]}
        self.state["_evo_cache"] = {"ts": now, "ev": ev}
        return ev

    # ------------------------------------------------------------------ rapor
    def status(self) -> Dict[str, Any]:
        with _lock:
            by: Dict[str, List[float]] = {}
            for c in self.closed:
                if c["outcome"] != "NO_DATA":
                    by.setdefault(c["horizon"], []).append(c["net_pct"])
            led = {h: {"n": len(v), "mean_net": round(statistics.fmean(v), 3), "hit_pct": round(100.0 * sum(1 for x in v if x > 0) / len(v), 1)}
                   for h, v in by.items()}
            opens = []
            for p in self.open:
                e = p["entry"]
                opens.append({"symbol": p["symbol"], "market": p["market"], "horizon": p["horizon"], "tier": p.get("tier"), "signals": p["signals"],
                              "pnl_pct": round((p["last_px"] / e - 1.0) * 100.0, 2), "stop_pct": round(p["stop_pct"], 2),
                              "tp_pct": p["tp_pct"], "trail_pct": p["trail_pct"], "armed": p["armed"], "tp_ext": p["tp_ext"],
                              "age_h": round((time.time() - p["opened_ts"]) / 3600.0, 1), "plans": p.get("plans")})
            return {"mode": "KÂĞIT (gerçek para yok; BinanceTR/BIST dışı)", "open": opens, "n_open": len(self.open), "closed_n": len(self.closed),
                    "ledger_by_horizon": led, "paused_until": self.state.get("pause_until") or None, "evolution": self.evolution(),
                    "evidence": "n>=30, >=3 gün, deneme barajı olmadan hiçbir ufuk 'kârlı' sayılmaz"}


horizon_book = HorizonBook()
