"""
DARWIN ARENA ROTASYONU — 2 saatlik Canlı Podyum + 30 dk ekstra dalgalar + sürekli kendi kendine yarış
======================================================================================================

Mevcut parçaların üzerine kurulur (paralel sistem DEĞİL):
  * Gölge arena girişi : LiveTradeManager.open_shadow_position (reason içinde "DARWIN" -> kota bypass)
  * TP/SL              : services.risk_engine.levels.finalize_levels (tek TP/SL hattı)
  * Rejim / duruş      : autonomous_council.current_state (active_regime / active_stance)
  * Genler             : data/darwin_genetics.json (DarwinTournamentEngine ile ORTAK dosya)

Döngü (TSİ duvar saatine hizalı):
  * Çift saat başı (00,02,04...)  -> ROTATION : canlı podyum, 4 Kripto / 4 NASDAQ / 2 BIST (toplam <= 10)
  * Her :30 ve tek saat :00       -> EXTRA    : listedeki DİĞER (açık olmayan) ilk 4/4/2 ekstra dalga
  * Her dalga: SS (yapısal anlık görüntü JSON, Pillow varsa PNG de), dinamik TP/SL, iz sürücü simülasyonu
  * Her seçim <= 120 dk izlenir; TP / iz sürücü stop / SL / zaman aşımı ile sonuçlanır
  * Doğruluk: grup, sıra kutusu (rank), dalga türü ve evren-ortalamasına göre ALFA olarak ölçülür
  * Evrim: yeterli örnek birikince gen çarpanları + dış sinyal ağırlıkları küçük adımlarla evrilir

+2 geliştirme:
  (1) ALFA kıyası: seçimin getirisi, aynı pencerede AYNI piyasanın evren ortalamasından çıkarılır
      (yükselen piyasada "doğru tespit" yanılsamasını engeller).
  (2) Uyarlanabilir kısma: grubun son 12 sonuçta isabeti <%30 ise ekstra dalga kotası yarıya iner;
      konsey DEFENSE duruşundaysa/çöküş rejimindeki kriptoda ekstra dalga en fazla 2 varlıkla sınırlanır.

Dış sinyaller (X / sosyal / haber / makro / ML): AĞ ERİŞİMİ YOKTUR. Sinyal sağlayıcıları iki yolla bağlanır:
  - register_signal_provider(name, fn(symbol, market, tick) -> [-1, 1])
  - data/external_signals.json  (herhangi bir haber/X toplayıcı iş yazar; 3 saatten eskiyse yok sayılır)
    {"BTCUSDT": {"x": 0.4, "news": -0.2}, "_macro": {"macro": -0.3}}
"""
from __future__ import annotations

import json
import os
import statistics
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from core.logger import logger


def bridge_row(sym: str):
    """Router sıralama köprüsünden taze satır (yoksa/bayatsa None)."""
    try:
        from services.engine.rank_bridge import get_row
        return get_row(sym)
    except Exception:
        return None

TRT = timezone(timedelta(hours=3))

# --- Kurallar -----------------------------------------------------------------------------------
QUOTA = {"CRYPTO": 4, "NASDAQ": 4, "BIST": 2}          # grup başına dalga kotası
TOTAL_MAX = 10                                          # dalga başına toplam elit varlık
MAX_TRACK_SECONDS = 7200                                # 2 saat
MAX_CONCURRENT_OPEN = 40                                # sonsuz büyümeye karşı güvenlik tavanı
REENTRY_COOLDOWN_S = 1800                               # kaybeden sembol 30 dk tekrar seçilmez
EVOLVE_MIN_SAMPLES = 16
EVOLVE_WINDOW = 60
GENE_STEP = 0.04
GENE_MIN, GENE_MAX = 0.4, 2.5
STALE_TICK_S = 600
CLOSED_KEEP = 600
SS_KEEP = 200

GENE_OF_COMPONENT = {
    "vol": "vol_weight_mult",
    "xr": "xr_weight_mult",
    "cmf": "cmf_weight_mult",
    "fomo": "fomo_penalty_mult",
    "defier": "bearish_defier_weight_mult",
}
BULL_REGIMES = ("BULL", "MEGA_BULL", "TRENDING_BULL", "MEGA_BULL_PARABOLIC")
CRASH_REGIMES = ("PANIC_CRASH", "CRASH", "CAPITULATION")

# İşlem görmeyen endeks/gösterge sembolleri: gölge arenaya girmez (VIX, XU100 gibi)
INDEX_SYMBOLS = {"VIX", "VXX_IDX", "XU100", "XU030", "XU050", "XBANK", "SPX", "NDX", "DJI", "DXY", "US10Y", "TNX",
                 "SPY", "QQQ", "DIA", "IWM", "USDOLLAR", "BIST100", "BTC.D", "ETH.D", "USDT.D"}

_DEFAULT_ATR = {"CRYPTO": 1.6, "NASDAQ": 1.0, "BIST": 1.0}
_SL_FLOOR = {"CRYPTO": 1.2, "NASDAQ": 0.8, "BIST": 0.8}
_TP_CAP = {"CRYPTO": 12.0, "NASDAQ": 6.0, "BIST": 6.0}


def _f(v: Any, d: float = 0.0) -> float:
    try:
        x = float(v)
        return x if x == x else d      # NaN koruması
    except (TypeError, ValueError):
        return d


def _clip(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def group_of(tick: Dict[str, Any]) -> Optional[str]:
    m = str(tick.get("market") or "").upper()
    if m == "CRYPTO":
        return "CRYPTO"
    if m in ("NASDAQ", "US_STOCK", "STOCK", "NYSE"):
        return "NASDAQ"
    if m == "BIST":
        return "BIST"
    return None


def _atomic_write(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_json(path: str, default: Any) -> Any:
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                return json.load(fh)
    except Exception as e:
        logger.warning(f"[ARENA ROTATION] {path} okunamadı: {e}")
    return default


class DarwinArenaRotation:
    def __init__(self, data_dir: Optional[str] = None):
        self._lock = threading.RLock()
        self.data_dir = data_dir or os.path.join(os.getcwd(), "data")
        self.ss_dir = os.path.join(self.data_dir, "darwin_arena_ss")
        self.picks_file = os.path.join(self.data_dir, "darwin_arena_picks.json")
        self.state_file = os.path.join(self.data_dir, "darwin_arena_state.json")
        self.genetics_file = os.path.join(self.data_dir, "darwin_genetics.json")
        self.external_file = os.path.join(self.data_dir, "external_signals.json")
        self.weights_file = os.path.join(self.data_dir, "darwin_learned_weights.json")   # market_router okur

        self.providers: Dict[str, Callable[[str, str, Dict[str, Any]], float]] = {}
        # Enjeksiyon noktaları (test + canlı bağlama)
        self.open_shadow_fn: Optional[Callable[..., Any]] = None
        self.market_open_fn: Optional[Callable[[str, str], bool]] = None
        self.regime_fn: Optional[Callable[[], Dict[str, str]]] = None
        self.macro_level_fn: Optional[Callable[[], int]] = None

        store = _read_json(self.picks_file, {})
        self.open_picks: List[Dict[str, Any]] = store.get("open", [])
        self.closed_picks: List[Dict[str, Any]] = store.get("closed", [])
        self.cycle_refs: Dict[str, Dict[str, Dict[str, float]]] = store.get("cycle_refs", {})
        st = _read_json(self.state_file, {})
        self.state: Dict[str, Any] = {
            "cycle_seq": 0, "last_slot": "", "last_cycle_ts": 0.0, "last_rotation_ts": 0.0,
            "evolutions": 0, "last_evolved_closed_n": 0, "ext_weights": {}, "reentry": {},
            "last_error": "",
        }
        self.state.update(st)
        self._register_builtin_providers()

    # ------------------------------------------------------------------ kalıcılık
    def _save(self) -> None:
        with self._lock:
            _atomic_write(self.picks_file, {
                "open": self.open_picks,
                "closed": self.closed_picks[-CLOSED_KEEP:],
                "cycle_refs": self.cycle_refs,
            })
            _atomic_write(self.state_file, self.state)

    # ------------------------------------------------------------------ genler
    def get_genes(self) -> Dict[str, float]:
        g = _read_json(self.genetics_file, {})
        out = {}
        for gene in GENE_OF_COMPONENT.values():
            out[gene] = _clip(_f(g.get(gene), 1.0), GENE_MIN, GENE_MAX)
        return out

    def _write_genes(self, genes: Dict[str, float], win_rate: float) -> None:
        g = _read_json(self.genetics_file, {})
        g.update({k: round(v, 4) for k, v in genes.items()})
        g["total_arena_rounds"] = int(g.get("total_arena_rounds", 0) or 0) + 1
        g["arena_win_rate_pct"] = round(win_rate, 2)
        g["last_mutation_time"] = time.time()
        _atomic_write(self.genetics_file, g)

    # ------------------------------------------------------------------ rejim / konsey
    def _regime(self) -> Dict[str, str]:
        if self.regime_fn:
            try:
                return self.regime_fn()
            except Exception:
                pass
        try:
            from services.engine.autonomous_council import autonomous_council
            s = autonomous_council.current_state
            return {"regime": str(s.get("active_regime", "")).upper(), "stance": str(s.get("active_stance", "")).upper()}
        except Exception:
            return {"regime": "", "stance": ""}

    # ------------------------------------------------------------------ dış sinyaller
    def register_signal_provider(self, name: str, fn: Callable[[str, str, Dict[str, Any]], float]) -> None:
        self.providers[name] = fn

    def _register_builtin_providers(self) -> None:
        def oscillator(sym, mkt, t):
            rsi = _f(t.get("rsi_mtf", t.get("rsi")), 50.0)
            if rsi > 75:
                return -0.6
            if rsi < 30:
                return 0.3
            return 0.4 if 45 <= rsi <= 65 else 0.0

        def macro_regime(sym, mkt, t):
            r = self._regime().get("regime", "")
            if any(c in r for c in CRASH_REGIMES):
                return -0.5
            if any(b in r for b in BULL_REGIMES):
                return 0.3
            return 0.0

        def external_file(sym, mkt, t):
            data = self._external()
            row = data.get(sym) or {}
            macro = data.get("_macro") or {}
            vals = [_f(v) for v in list(row.values()) + list(macro.values()) if isinstance(v, (int, float))]
            return _clip(sum(vals) / len(vals), -1, 1) if vals else 0.0

        self.providers.setdefault("oscillator", oscillator)
        self.providers.setdefault("macro_regime", macro_regime)
        self.providers.setdefault("external_file", external_file)

    def _external(self) -> Dict[str, Any]:
        try:
            if not os.path.exists(self.external_file):
                return {}
            if time.time() - os.path.getmtime(self.external_file) > 3 * 3600:
                return {}
            return _read_json(self.external_file, {}) or {}
        except Exception:
            return {}

    def _signals(self, sym: str, mkt: str, tick: Dict[str, Any]) -> Dict[str, float]:
        out = {}
        for name, fn in list(self.providers.items()):
            try:
                out[name] = _clip(_f(fn(sym, mkt, tick)), -1.0, 1.0)
            except Exception as e:
                logger.warning(f"[ARENA SIGNAL] {name} hata: {e}")
        return out

    # ------------------------------------------------------------------ piyasa açık mı (GRUBA göre)
    def _is_open(self, sym: str, group: str) -> bool:
        """Tick'in grubuna göre seans kontrolü. BIST kodu '.IS'siz gelirse doğrulayıcı NASDAQ sanıp 'açık'
        diyebilir; bu yüzden BIST için .IS eklenerek sorulur."""
        if self.market_open_fn:
            try:
                return bool(self.market_open_fn(sym, group))
            except Exception:
                return False
        try:
            from services.risk_engine.market_hours import market_hours_validator as v
            q = sym if (group != "BIST" or sym.endswith(".IS")) else f"{sym}.IS"
            return bool(v.is_market_open(q)[0])
        except Exception:
            return True       # doğrulayıcı yoksa tick'teki is_open bayrağına güven

    # ------------------------------------------------------------------ sıralama
    def score_asset(self, tick: Dict[str, Any], genes: Dict[str, float], regime: str,
                    use_momentum: bool = True) -> Dict[str, Any]:
        sym = str(tick.get("symbol") or "")
        mkt = group_of(tick) or "CRYPTO"
        vol = _clip(_f(tick.get("volume_ratio"), 1.0) - 1.0, 0.0, 4.0) * 6.0
        xr = _clip(_f(tick.get("xray_ratio"), 1.0) - 1.0, -0.5, 2.0) * 8.0
        cmf = _clip(_f(tick.get("cmf")), -0.5, 0.5) * 20.0
        chg = _f(tick.get("change_pct"))
        rsi = _f(tick.get("rsi_mtf", tick.get("rsi")), 50.0)
        fomo = -max(0.0, rsi - 75.0) * 0.8
        # Momentum ve 'defier' (düşüş rejiminde change_pct>0 bonusu) YÜKSELMİŞ varlığı ödüllendirir; router köprüsü
        # varken (yükselmemiş adayı öne alan skor zaten conf içinde) ikisi de kapalıdır.
        defier = 5.0 if use_momentum and (any(c in regime for c in CRASH_REGIMES) or "BEAR" in regime) and chg > 0 else 0.0
        mom = _clip(chg, -5.0, 8.0) * 0.8 if use_momentum else 0.0
        conf = _f(tick.get("confidence"), 50.0)
        comps = {"vol": vol, "xr": xr, "cmf": cmf, "fomo": fomo, "defier": defier}
        signed = {k: v * genes[GENE_OF_COMPONENT[k]] for k, v in comps.items()}
        sig = self._signals(sym, mkt, tick)
        w = self.state.get("ext_weights", {})
        ext = _clip(sum(sig[n] * _f(w.get(n), 1.0) for n in sig) * 6.0, -12.0, 12.0)
        score = conf + mom + sum(signed.values()) + ext
        return {"score": round(score, 3), "components": {k: round(v, 4) for k, v in comps.items()},
                "momentum": round(mom, 3), "signals": sig, "ext": round(ext, 3)}

    def rank_assets(self, ticks: Dict[str, Any], exclude: Optional[set] = None) -> Dict[str, List[Dict[str, Any]]]:
        genes = self.get_genes()
        regime = self._regime().get("regime", "")
        exclude = exclude or set()
        now = time.time()
        out: Dict[str, List[Dict[str, Any]]] = {"CRYPTO": [], "NASDAQ": [], "BIST": []}
        # Hisse/ETF'in kripto "tokenı" (GOOGLBUSDT, QQQBUSDT...) kripto adayı DEĞİLDİR: gerçek hissenin sembolüyle eşleşen 'B' sonekli taban elenir
        stock_syms = {str(v.get("symbol") or k).upper() for k, v in ticks.items() if isinstance(v, dict) and group_of(v) == "NASDAQ"}
        for key, t in ticks.items():
            if not isinstance(t, dict):
                continue
            g = group_of(t)
            sym = str(t.get("symbol") or key).upper()
            if not g or sym in exclude or _f(t.get("price")) <= 0:
                continue
            if sym.lstrip("^") in INDEX_SYMBOLS or sym.startswith("^"):
                continue                      # endeks/gösterge işlem görmez
            # [R10] Karne kirliliği: stabil/sentetik USD (RLUSD, XUSD...), meme ve TRY kotalı (gerçek Binance TR varlıkları, TL
            # fiyatıyla TP/SL %15-18 gibi saçma seviyeler üretiyordu) arena seçimine girmez.
            try:
                from services.engine.fair_rank import is_toxic_crypto_symbol as _tox
                if g == "CRYPTO" and _tox(sym, "CRYPTO"):
                    continue
            except Exception:
                pass
            if sym.endswith("_TRY") or (g == "CRYPTO" and sym.endswith("TRY")):
                continue
            if g == "CRYPTO" and sym.endswith("USDT"):
                _base = sym[:-4]
                if len(_base) > 2 and _base.endswith("B") and _base[:-1] in stock_syms:
                    continue
            ts = t.get("last_updated_ts")
            if ts and now - _f(ts) > STALE_TICK_S:
                continue                      # bayat veri ile seçim yapma
            if t.get("is_open") is False or not self._is_open(sym, g):
                continue                      # kapalı piyasa çöp veri üretir
            brow = bridge_row(sym)
            if brow is not None:
                # Canlı matris (router) bu varlığı değerlendirdi: TEK KAYNAK. Podyum-uygun değilse (tier<2, geç kalınmış,
                # veri bloklu) arena da seçmez -> "yüksekten alınmaz" ilkesi iki yerde farklı uygulanmaz.
                if not brow.get("podium_eligible"):
                    continue
                t = dict(t)
                t["confidence"] = min(float(brow.get("rank_key") or brow.get("confidence_score") or 50.0), 110.0)
                if not _f(t.get("hedef_pct")) and _f(brow.get("runway_pct")) > 0:
                    t["hedef_pct"] = _f(brow.get("runway_pct"))
                sc = self.score_asset(t, genes, regime, use_momentum=False)
                sc["tier"] = int(brow.get("tier") or 0)
                sc["source"] = "ROUTER"
            else:
                # Köprü bayat/yok (canlı matris hesaplanmıyor): eski skor YÜKSELMİŞ varlığı ödüllendirir (momentum). Gece yarısı bu yolla
                # ZK(+%15), DUSK, PYTH gibi zaten yükselmiş coinler seçildi. İvmelenmiş/aşırı alımlı varlık seçilmez (yalnız yedek yol).
                if _f(t.get("change_pct")) >= 3.0 or _f(t.get("rsi_mtf", t.get("rsi")), 50.0) >= 65.0:
                    continue
                sc = self.score_asset(t, genes, regime)
                sc["tier"] = 2
                sc["source"] = "ARENA"
            out[g].append({"symbol": sym, "group": g, "tick": t, **sc})
        for g in out:
            out[g].sort(key=lambda r: (r.get("tier", 2), r["score"]), reverse=True)
        return out

    # ------------------------------------------------------------------ dinamik TP/SL
    def compute_levels(self, tick: Dict[str, Any], group: str) -> Dict[str, float]:
        price = _f(tick.get("price"))
        atr_pct = _f(tick.get("atr_pct"))
        if atr_pct <= 0 and _f(tick.get("atr")) > 0 and price > 0:
            atr_pct = _f(tick.get("atr")) / price * 100.0
        if atr_pct <= 0:
            hi, lo = _f(tick.get("high"), price), _f(tick.get("low"), price)
            rng = (hi - lo) / price * 100.0 if price > 0 and hi > lo else 0.0
            atr_pct = _clip(rng * 0.35, 0.0, 8.0) or _DEFAULT_ATR[group]
        sl = max(atr_pct * 1.5, _SL_FLOOR[group])
        tp = _f(tick.get("hedef_pct"))
        tp = _clip(tp, 0.0, _TP_CAP[group]) if tp > 0 else atr_pct * 3.0
        tp = max(tp, sl * 1.8)
        try:
            from services.risk_engine.levels import finalize_levels
            tp, sl, info = finalize_levels(str(tick.get("symbol")), group, price, price * atr_pct / 100.0, tp, sl)
        except Exception as e:
            logger.warning(f"[ARENA LEVELS] finalize_levels kullanılamadı ({e}); ham seviye.")
        tp = min(tp, _TP_CAP[group] * 1.5)
        return {"tp_pct": round(tp, 3), "sl_pct": round(sl, 3), "atr_pct": round(atr_pct, 3),
                "trail_pct": round(max(sl * 0.6, 0.4), 3), "trail_arm_pct": round(tp * 0.5, 3)}

    # ------------------------------------------------------------------ dalga kotası
    def _rolling_hit(self, group: str, n: int = 12) -> Optional[float]:
        rows = [p for p in self.closed_picks if p.get("group") == group][-n:]
        if len(rows) < n:
            return None
        return sum(1 for p in rows if p.get("win")) / len(rows)

    def _wave_quota(self, kind: str) -> Dict[str, int]:
        q = dict(QUOTA)
        if kind != "EXTRA":
            return q
        rg = self._regime()
        for g in q:
            hit = self._rolling_hit(g)
            if hit is not None and hit < 0.30:
                q[g] = max(1, q[g] // 2)
        if rg.get("stance") in ("DEFENSE", "GUARD") or any(c in rg.get("regime", "") for c in CRASH_REGIMES):
            q["CRYPTO"] = min(q["CRYPTO"], 2)
        lvl = self._macro_level()
        if lvl >= 2:                                   # makro radar: haber şoku -> ekstra dalga en fazla 2'şer varlık
            q["CRYPTO"], q["NASDAQ"] = min(q["CRYPTO"], 2), min(q["NASDAQ"], 2)
        return q

    def _macro_level(self) -> int:
        if self.macro_level_fn:
            try:
                return int(self.macro_level_fn())
            except Exception:
                return 0
        try:
            from services.engine.macro_event_radar import macro_event_radar
            return int(macro_event_radar.get_defense()["level"])
        except Exception:
            return 0

    # ------------------------------------------------------------------ dalga
    def run_cycle(self, ticks: Dict[str, Any], kind: str = "EXTRA", now: Optional[float] = None) -> Dict[str, Any]:
        now = now or time.time()
        with self._lock:
            self.track(ticks, now)
            open_syms = {p["symbol"] for p in self.open_picks}
            cool = {s for s, until in self.state.get("reentry", {}).items() if until > now}
            ranked = self.rank_assets(ticks, exclude=open_syms | cool)
            quota = self._wave_quota(kind)
            room = MAX_CONCURRENT_OPEN - len(self.open_picks)
            seq = self.state["cycle_seq"] = int(self.state.get("cycle_seq", 0)) + 1
            stamp = datetime.fromtimestamp(now, TRT)
            cycle_id = f"ARENA-{kind[:3]}-{stamp.strftime('%Y%m%d-%H%M')}-{seq}"

            chosen: List[Dict[str, Any]] = []
            for g in ("CRYPTO", "NASDAQ", "BIST"):
                chosen.extend(ranked[g][:quota[g]])
            chosen.sort(key=lambda r: r["score"], reverse=True)
            chosen = chosen[:min(TOTAL_MAX, max(0, room))]
            if not chosen:                       # veri yok / tavan dolu: SS ve seq üretme
                self.state["cycle_seq"] = seq - 1
                return {"cycle_id": cycle_id, "kind": kind, "picks": [], "snapshot": {}, "quota": quota}

            # Alfa kıyası için evren referans fiyatları
            ref: Dict[str, Dict[str, float]] = {"CRYPTO": {}, "NASDAQ": {}, "BIST": {}}
            for key, t in ticks.items():
                if isinstance(t, dict) and group_of(t) and _f(t.get("price")) > 0:
                    ref[group_of(t)][str(t.get("symbol") or key).upper()] = _f(t.get("price"))
            self.cycle_refs[cycle_id] = ref

            rank_in_group: Dict[str, int] = {}
            picks = []
            for r in chosen:
                g, t = r["group"], r["tick"]
                rank_in_group[g] = rank_in_group.get(g, 0) + 1
                lv = self.compute_levels(t, g)
                price = _f(t.get("price"))
                vol_r, xr_r = _f(t.get("volume_ratio"), 1.0), _f(t.get("xray_ratio"), 1.0)
                muazzam = vol_r >= 2.5 and xr_r >= 1.0
                shadow_ok = self._enter_shadow(r["symbol"], g, price, lv, kind, rank_in_group[g], muazzam)
                pick = {
                    "id": f"{cycle_id}:{r['symbol']}", "cycle_id": cycle_id, "kind": kind,
                    "symbol": r["symbol"], "group": g, "rank": rank_in_group[g],
                    "score": r["score"], "components": r["components"], "signals": r["signals"],
                    "muazzam": muazzam, "source": r.get("source", "?"), "entry": price, "peak": price, "trough": price,
                    "tp_pct": lv["tp_pct"], "sl_pct": lv["sl_pct"], "trail_pct": lv["trail_pct"],
                    "trail_arm_pct": lv["trail_arm_pct"], "stop_pct": -lv["sl_pct"],
                    "opened_ts": now, "shadow_opened": bool(shadow_ok), "council": self._regime(),
                }
                picks.append(pick)
            self.open_picks.extend(picks)
            if kind == "ROTATION":
                self.state["last_rotation_ts"] = now
            self.state["last_cycle_ts"] = now
            ss = self._snapshot(cycle_id, kind, stamp, picks, ranked, quota)
            self._prune_refs()
            self._save()
        logger.info(f"🏛️ [ARENA {kind}] {cycle_id}: {len(picks)} varlık "
                    f"(K:{sum(p['group']=='CRYPTO' for p in picks)} N:{sum(p['group']=='NASDAQ' for p in picks)} "
                    f"B:{sum(p['group']=='BIST' for p in picks)}) | SS: {ss.get('json')}")
        return {"cycle_id": cycle_id, "kind": kind, "picks": picks, "snapshot": ss, "quota": quota}

    def _enter_shadow(self, symbol, group, price, lv, kind, rank, muazzam) -> bool:
        try:
            fn = self.open_shadow_fn
            if fn is None:
                from services.market_feed.live_stream import live_trade_manager
                fn = live_trade_manager.open_shadow_position
            reason = f"DARWIN_ARENA_{kind}_R{rank}{'_MUAZZAM' if muazzam else ''}"
            res = fn(symbol, side="BUY", tp_pct=lv["tp_pct"], sl_pct=lv["sl_pct"],
                     entry_price_override=price, reason=reason, market=group, bypass_quota=True)
            return res is not None
        except Exception as e:
            logger.warning(f"[ARENA SHADOW] {symbol} gölgeye alınamadı: {e}")
            return False

    # ------------------------------------------------------------------ SS (yapısal anlık görüntü)
    def _snapshot(self, cycle_id, kind, stamp, picks, ranked, quota) -> Dict[str, Any]:
        doc = {
            "cycle_id": cycle_id, "kind": kind, "time_trt": stamp.strftime("%Y-%m-%d %H:%M:%S"),
            "council": self._regime(), "quota": quota,
            "podium": [{k: p[k] for k in ("group", "rank", "symbol", "score", "entry", "tp_pct", "sl_pct",
                                          "trail_pct", "muazzam", "shadow_opened")} for p in picks],
            "next_in_line": {g: [{"symbol": r["symbol"], "score": r["score"]} for r in ranked[g][quota[g]:quota[g] + 3]]
                             for g in ranked},
        }
        res: Dict[str, Any] = {"json": None, "png": None}
        try:
            os.makedirs(self.ss_dir, exist_ok=True)
            base = os.path.join(self.ss_dir, f"ss_{stamp.strftime('%Y%m%d_%H%M%S')}_{kind}")
            _atomic_write(base + ".json", doc)
            res["json"] = base + ".json"
            res["png"] = self._render_png(base + ".png", doc)
            files = sorted(f for f in os.listdir(self.ss_dir))
            for old in files[:-SS_KEEP]:
                try:
                    os.unlink(os.path.join(self.ss_dir, old))
                except OSError:
                    pass
        except Exception as e:
            logger.warning(f"[ARENA SS] kaydedilemedi: {e}")
        return res

    def _render_png(self, path: str, doc: Dict[str, Any]) -> Optional[str]:
        try:
            from PIL import Image, ImageDraw     # opsiyonel bağımlılık
        except Exception:
            return None
        try:
            rows = doc["podium"]
            h = 70 + 26 * (len(rows) + 1)
            img = Image.new("RGB", (760, h), (14, 18, 28))
            d = ImageDraw.Draw(img)
            d.text((12, 10), f"DARWIN CANLI PODYUM  {doc['kind']}  {doc['time_trt']} TSI", fill=(240, 240, 240))
            d.text((12, 30), f"Konsey: {doc['council'].get('regime')} / {doc['council'].get('stance')}", fill=(160, 170, 190))
            y = 60
            for r in rows:
                d.text((12, y), f"{r['group']:<7} #{r['rank']}  {r['symbol']:<14} skor {r['score']:>7.2f}  "
                                f"giris {r['entry']:<12} TP %{r['tp_pct']}  SL %{r['sl_pct']}"
                                f"{'  *MUAZZAM*' if r['muazzam'] else ''}", fill=(120, 230, 150))
                y += 26
            img.save(path)
            return path
        except Exception as e:
            logger.warning(f"[ARENA SS PNG] {e}")
            return None

    # ------------------------------------------------------------------ izleme (iz sürücü simülasyonu)
    def track(self, ticks: Dict[str, Any], now: Optional[float] = None) -> List[Dict[str, Any]]:
        now = now or time.time()
        done: List[Dict[str, Any]] = []
        with self._lock:
            still = []
            for p in self.open_picks:
                t = self._find_tick(ticks, p["symbol"])
                px = _f(t.get("price")) if t else 0.0
                age = now - p["opened_ts"]
                outcome = None
                if px > 0:
                    e = p["entry"]
                    p["peak"], p["trough"] = max(p["peak"], px), min(p["trough"], px)
                    pnl = (px / e - 1.0) * 100.0
                    peak_pnl = (p["peak"] / e - 1.0) * 100.0
                    if peak_pnl >= p["trail_arm_pct"]:               # iz sürücü kurulur
                        p["stop_pct"] = max(p["stop_pct"], peak_pnl - p["trail_pct"], 0.1)
                    if pnl >= p["tp_pct"]:
                        outcome = "TP"
                    elif pnl <= p["stop_pct"]:
                        outcome = "TRAIL_STOP" if p["stop_pct"] > 0 else "SL"
                    elif age >= MAX_TRACK_SECONDS:
                        outcome = "TIMEOUT"
                elif age >= MAX_TRACK_SECONDS + 1800:
                    outcome = "NO_DATA"                              # fiyat hiç gelmedi: öğrenmeye katma
                if outcome:
                    done.append(self._close(p, px, outcome, ticks, now))
                else:
                    still.append(p)
            self.open_picks = still
            if done:
                self.closed_picks.extend(done)
                self.closed_picks = self.closed_picks[-CLOSED_KEEP:]
                self._maybe_evolve()
                self._export_learned_weights(now)
                self._prune_refs()
                self._save()
        return done

    # ------------------------------------------------------------------ Darwin -> canlı matris geri besleme
    def _export_learned_weights(self, now: Optional[float] = None, window_s: float = 6 * 3600,
                                min_n: int = 3, throttle_s: float = 600.0) -> bool:
        """Son 6 saatin KANITLANMIŞ sonuçlarından sembol bazlı küçük bonus/ceza yazar
        (data/darwin_learned_weights.json — daha önce hiçbir yerde yazılmıyordu, okuyucu hep 0 dönüyordu).
        Sınırlar: bonus +2..+4, ceza -3..-6, süreli (6 sa); router ayrıca [-8,+5] ile kırpar."""
        now = now or time.time()
        if now - float(self.state.get("last_weights_export", 0.0)) < throttle_s:
            return False
        rows = [p for p in self.closed_picks if p.get("learn", True) and now - float(p.get("closed_ts", 0)) <= window_s]
        by: Dict[str, List[Dict[str, Any]]] = {}
        for p in rows:
            by.setdefault(str(p["symbol"]).upper(), []).append(p)
        winners, toxic = {}, {}
        for sym, rs in by.items():
            if len(rs) < min_n:
                continue
            hit = sum(1 for r in rs if r.get("win")) / len(rs)
            al = [r["alpha_pct"] for r in rs if r.get("alpha_pct") is not None]
            avg_alpha = statistics.fmean(al) if al else statistics.fmean([r.get("net_pct", 0.0) for r in rs])
            scale = min(1.0, (len(rs) - min_n) / 5.0)
            if hit >= 0.67 and avg_alpha > 0:
                winners[sym] = {"score_bonus": round(2.0 + 2.0 * scale, 2), "expires_at": now + window_s,
                                "n": len(rs), "hit": round(hit, 2)}
            elif hit <= 0.25 and avg_alpha < 0:
                toxic[sym] = {"score_penalty": -round(3.0 + 3.0 * scale, 2), "expires_at": now + window_s,
                              "n": len(rs), "hit": round(hit, 2)}
        old = _read_json(self.weights_file, {}) or {}
        doc = {"updated_ts": now, "proven_winners": winners, "penalized_symbols": toxic,
               "regime_group_adaptations": old.get("regime_group_adaptations", {})}
        try:
            _atomic_write(self.weights_file, doc)
            self.state["last_weights_export"] = now
            return True
        except Exception as e:
            logger.warning(f"[ARENA WEIGHTS] yazılamadı: {e}")
            return False

    @staticmethod
    def _find_tick(ticks: Dict[str, Any], symbol: str) -> Optional[Dict[str, Any]]:
        t = ticks.get(symbol)
        if isinstance(t, dict):
            return t
        for k, v in ticks.items():
            if isinstance(v, dict) and str(v.get("symbol") or k).upper() == symbol:
                return v
        return None

    def _close(self, p, px, outcome, ticks, now) -> Dict[str, Any]:
        from core.markets import get_profile
        e = p["entry"]
        pnl = ((px / e - 1.0) * 100.0) if px > 0 else 0.0
        cost = get_profile(p["group"]).round_trip_cost_pct
        net = pnl - cost
        ref = self.cycle_refs.get(p["cycle_id"], {}).get(p["group"], {})
        rets = []
        for sym, p0 in ref.items():
            t = self._find_tick(ticks, sym)
            if t and _f(t.get("price")) > 0 and p0 > 0:
                rets.append((_f(t.get("price")) / p0 - 1.0) * 100.0)
        uni = statistics.fmean(rets) if len(rets) >= 5 else None
        alpha = round(pnl - uni, 3) if uni is not None else None
        # Hiç hareket etmemiş (kapalı piyasa / donmuş fiyat) seçim 'kayıp' sayılıp öğrenmeyi bozmaz: 18 kapanışın 8'i böyleydi.
        if outcome == "TIMEOUT" and p.get("peak") == e and p.get("trough") == e:
            outcome = "NO_MOVEMENT"
        win = outcome in ("TP", "TRAIL_STOP", "TIMEOUT") and net > 0
        row = dict(p)
        row.update({"closed_ts": now, "exit": px, "outcome": outcome, "pnl_pct": round(pnl, 3),
                    "net_pct": round(net, 3), "universe_ret_pct": None if uni is None else round(uni, 3),
                    "alpha_pct": alpha, "win": bool(win), "learn": outcome not in ("NO_DATA", "NO_MOVEMENT"),
                    "mfe_pct": round((p["peak"] / e - 1.0) * 100.0, 3),
                    "mae_pct": round((p["trough"] / e - 1.0) * 100.0, 3)})
        if outcome == "SL" or (outcome != "NO_DATA" and not win and net < 0):
            self.state.setdefault("reentry", {})[p["symbol"]] = now + REENTRY_COOLDOWN_S
        return row

    def _prune_refs(self) -> None:
        live = {p["cycle_id"] for p in self.open_picks}
        for cid in list(self.cycle_refs):
            if cid not in live:
                del self.cycle_refs[cid]
        now = time.time()
        self.state["reentry"] = {s: u for s, u in self.state.get("reentry", {}).items() if u > now}

    # ------------------------------------------------------------------ evrim
    def _maybe_evolve(self) -> Optional[Dict[str, Any]]:
        learn = [p for p in self.closed_picks if p.get("learn", True)]
        if len(learn) - int(self.state.get("last_evolved_closed_n", 0)) < 8 or len(learn) < EVOLVE_MIN_SAMPLES:
            return None
        return self.evolve()

    @staticmethod
    def _edge(rows: List[Dict[str, Any]], getter: Callable[[Dict[str, Any]], Optional[float]]) -> float:
        pairs = [(getter(r), r.get("alpha_pct") if r.get("alpha_pct") is not None else r["net_pct"]) for r in rows]
        pairs = [(a, b) for a, b in pairs if a is not None]
        if len(pairs) < 8:
            return 0.0
        med = statistics.median(a for a, _ in pairs)
        hi = [b for a, b in pairs if a > med]
        lo = [b for a, b in pairs if a <= med]
        if len(hi) < 3 or len(lo) < 3:
            return 0.0
        return statistics.fmean(hi) - statistics.fmean(lo)

    def evolve(self) -> Dict[str, Any]:
        with self._lock:
            learn = [p for p in self.closed_picks if p.get("learn", True)][-EVOLVE_WINDOW:]
            genes = self.get_genes()
            changes = {}
            genes_before = dict(genes)
            genetic_comps = {"vol": "vol", "xr": "xr", "cmf": "cmf", "fomo": "fomo", "defier": "defier"}
            for comp, _ in genetic_comps.items():
                gname = GENE_OF_COMPONENT[comp]
                # imzalı katkı: gen çarpanı bileşenle aynı yönde ölçeklediği için bileşen değeri yeterli
                edge = self._edge(learn, lambda r, c=comp: r.get("components", {}).get(c))
                if abs(edge) >= 0.10:
                    genes[gname] = round(_clip(genes[gname] * (1 + GENE_STEP * (1 if edge > 0 else -1)),
                                               GENE_MIN, GENE_MAX), 4)
            for g in genes:
                if genes[g] != genes_before[g]:
                    changes[g] = [genes_before[g], genes[g]]
            # dış sinyal sağlayıcı ağırlıkları
            w = self.state.setdefault("ext_weights", {})
            wchanges = {}
            for name in list(self.providers):
                edge = self._edge(learn, lambda r, n=name: (r.get("signals") or {}).get(n))
                if abs(edge) >= 0.10:
                    old = _f(w.get(name), 1.0)
                    new = round(_clip(old * (1 + GENE_STEP * (1 if edge > 0 else -1)), 0.0, 2.5), 4)
                    if new != old:
                        w[name] = new
                        wchanges[name] = [old, new]
            win_rate = 100.0 * sum(1 for p in learn if p.get("win")) / max(1, len(learn))
            self._write_genes(genes, win_rate)
            self.state["evolutions"] = int(self.state.get("evolutions", 0)) + 1
            self.state["last_evolved_closed_n"] = len([p for p in self.closed_picks if p.get("learn", True)])
            res = {"gene_changes": changes, "provider_weight_changes": wchanges,
                   "samples": len(learn), "win_rate_pct": round(win_rate, 2)}
            logger.info(f"🧬 [ARENA EVOLUTION] {res}")
            return res

    # ------------------------------------------------------------------ raporlama
    def accuracy_report(self) -> Dict[str, Any]:
        with self._lock:
            rows = [p for p in self.closed_picks if p.get("learn", True)]

            def agg(sel):
                if not sel:
                    return {"n": 0}
                al = [r["alpha_pct"] for r in sel if r.get("alpha_pct") is not None]
                return {"n": len(sel),
                        "hit_rate_pct": round(100.0 * sum(1 for r in sel if r["win"]) / len(sel), 2),
                        "avg_net_pct": round(statistics.fmean(r["net_pct"] for r in sel), 3),
                        "avg_alpha_pct": round(statistics.fmean(al), 3) if al else None}
            return {
                "overall": agg(rows),
                "by_group": {g: agg([r for r in rows if r["group"] == g]) for g in QUOTA},
                "by_rank": {str(k): agg([r for r in rows if r["rank"] == k]) for k in range(1, 5)},
                "by_kind": {k: agg([r for r in rows if r["kind"] == k]) for k in ("ROTATION", "EXTRA")},
                "muazzam_only": agg([r for r in rows if r.get("muazzam")]),
                "open_now": len(self.open_picks),
                "evolutions": self.state.get("evolutions", 0),
                "genes": self.get_genes(),
                "provider_weights": self.state.get("ext_weights", {}),
                "last_cycle_ts": self.state.get("last_cycle_ts"),
            }

    # ------------------------------------------------------------------ zamanlama
    @staticmethod
    def slot_for(now_ts: float) -> Dict[str, Any]:
        """TSİ duvar saatine göre 30 dk'lık slot + dalga türü."""
        dt = datetime.fromtimestamp(now_ts, TRT)
        minute_slot = 0 if dt.minute < 30 else 30
        slot = dt.strftime("%Y%m%d-%H") + f"{minute_slot:02d}"
        kind = "ROTATION" if (dt.hour % 2 == 0 and minute_slot == 0) else "EXTRA"
        nxt = dt.replace(minute=minute_slot, second=0, microsecond=0) + timedelta(minutes=30)
        return {"slot": slot, "kind": kind, "next_ts": nxt.timestamp()}

    def due(self, now_ts: Optional[float] = None) -> Optional[str]:
        """Bu 30 dk'lık slot için dalga henüz atılmadıysa türünü döner."""
        s = self.slot_for(now_ts or time.time())
        if self.state.get("last_slot") == s["slot"]:
            return None
        return s["kind"]

    async def run_loop(self, tick_source: Callable[[], Dict[str, Any]], poll_seconds: int = 30) -> None:
        import asyncio
        logger.info("🏛️ [ARENA ROTATION] 2s rotasyon + 30dk ekstra dalga döngüsü başladı.")
        while True:
            try:
                ticks = tick_source() or {}
                if ticks:
                    kind = self.due()
                    if kind:
                        s = self.slot_for(time.time())
                        res = self.run_cycle(ticks, kind)
                        # Slot, ancak seçim yapabildiysek mühürlenir; veri yoksa bir sonraki turda yeniden denenir.
                        if res["picks"]:
                            self.state["last_slot"] = s["slot"]
                            self._save()
                    else:
                        self.track(ticks)
            except Exception as e:
                self.state["last_error"] = f"{type(e).__name__}: {e}"
                logger.error(f"[ARENA ROTATION] döngü hatası: {e}")
            await asyncio.sleep(poll_seconds)


darwin_arena_rotation = DarwinArenaRotation()
