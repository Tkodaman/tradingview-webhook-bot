"""
NASDAQ GECİKME KAPATICI — 15 dk gecikmeli TradingView göstergelerini Alpaca IEX mumlarından taze hesaplayıp üzerine yazar
========================================================================================================================
Sorun: NASDAQ/BIST TradingView akışı 'delayed_streaming_900' (15 dk gecikmeli). Fiyat zaten Alpaca IEX ile eziliyor; göstergeler (RSI, MACD,
EMA20/50) 15 dk eski kalıyordu. Bu modül 15 dk ve 60 dk katmanlarını Alpaca mumlarından kendisi hesaplar.

TASARIM İLKELERİ (uydurma yok, belirsizlikte TradingView değeri kalır)
  * Yalnız ABD ANA SEANSINDA çalışır; kapalıyken TradingView değeri aynen kalır.
  * Katman başına yeterli mum yoksa (RSI/EMA/MACD ısınması) ya da son mum bayatsa o katman ezilmez.
  * TradingView'deki RSI ile fark çok büyükse (veri hatası şüphesi) katman ezilmez.
  * EMA200, ADX, Stoch, CMF, BB, CCI, hacim sütunları ve 120 dk katmanı DEĞİŞMEZ (yavaş katmanlar ya da IEX payı küçük olduğundan güvenilmez).
  * ATR de ezilmez: IEX yüksek/düşük aralığı konsolide kaynaktan dar olduğundan ATR %2-10 düşük çıkıyor (17 Eki ölçümü, 6 hisse).

ÖLÇÜLEN DOĞRULUK (17 Eki, Cuma kapanışı, 6 hisse, TradingView ile yan yana): ana seans 15 dk mumlarıyla 15 dk katmanı RSI farkı <=0.8, MACD/EMA
neredeyse aynı. 60 dk katman Alpaca'nın 1 saatlik mumlarından KURULMAZ (saat başına hizalı, RSI farkı 6'ya kadar); 15 dk ana seans
mumlarından 09:30 hizasıyla kurulur (RSI farkı <=0.2). Bu yüzden tek kaynak 15 dk ana seans mumlarıdır; son (oluşmakta olan) mum 1 dk
mumlardan eklenir. Canlı seansta oluşmakta olan mumun davranışı ilk açık seansta doğrulanır (sağlık: NasdaqFresh.snapshot()).

Saf fonksiyonlar (ağ yok, test edilir): ema, rsi_wilder, macd_lines, resample, layer, apply_overlay, plausible, build_layers.
Ağ kısmı: AlpacaBars (REST, zaman aşımlı, sayfalamalı) ve NasdaqFresh (arka plan iş parçacığı).
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

# vals sütun indeksleri (tradingview_live_client columns_mtf ile aynı sıra)
IDX_15 = {"rsi": 6, "macd": 7, "signal": 8, "ema20": 9, "ema50": 10}
IDX_60 = {"rsi": 27, "macd": 28, "signal": 29, "ema20": 30, "ema50": 31}
MIN_BARS = 80                 # EMA50 / MACD(26,9) / Wilder ısınması için asgari mum
RSI_MAX_DIFF = 35.0           # TradingView RSI'sından bu kadar sapma = veri hatası şüphesi (15 dk gecikme normal sapmayı bunun çok altında tutar)
MAX_BAR_AGE_S = {15: 20 * 60.0, 60: 75 * 60.0}   # son mumun (başlangıç + süre) en geç yaşı: bayat katman ezilmez

BARS_URL = "https://data.alpaca.markets/v2/stocks/bars"
HIST_DAYS = 20          # 15 dk ana seans mumu ~390 (15 işlem günü) -> 60 dk katmanı için ~97 mum
HIST_TTL_S = 300.0      # tamamlanmış mumlar nadiren değişir; 5 dk'da bir yenile
LIVE_EVERY_S = 20.0     # oluşmakta olan mum için 1 dk mumlar
LIVE_WINDOW_S = 3000    # son 50 dk (geçmiş yenilemesi arasındaki boşluğu da kapatır)
LAYER_TTL_S = 90.0      # çalışan iş parçacığı ölürse katman bu süreden sonra kullanılmaz


def ema(values: Sequence[float], n: int) -> List[float]:
    k = 2.0 / (n + 1.0)
    out: List[float] = []
    for i, v in enumerate(values):
        out.append(float(v) if i == 0 else float(v) * k + out[-1] * (1.0 - k))
    return out


def rsi_wilder(closes: Sequence[float], n: int = 14) -> Optional[float]:
    if len(closes) < n + 1:
        return None
    gains = [max(closes[i] - closes[i - 1], 0.0) for i in range(1, len(closes))]
    losses = [max(closes[i - 1] - closes[i], 0.0) for i in range(1, len(closes))]
    ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n
    for i in range(n, len(gains)):
        ag = (ag * (n - 1) + gains[i]) / n
        al = (al * (n - 1) + losses[i]) / n
    if al == 0:
        return 100.0 if ag > 0 else 50.0
    return 100.0 - 100.0 / (1.0 + ag / al)


def macd_lines(closes: Sequence[float], fast: int = 12, slow: int = 26, sig: int = 9) -> Optional[Tuple[float, float]]:
    if len(closes) < slow + sig:
        return None
    line = [a - b for a, b in zip(ema(closes, fast), ema(closes, slow))]
    signal = ema(line, sig)
    return line[-1], signal[-1]


def resample(bars: Sequence[Dict[str, Any]], minutes: int, offset_s: int = 0) -> List[Dict[str, Any]]:
    """Mumları (t=epoch s başlangıç, o,h,l,c,v) `minutes` dakikalık mumlara toplar. offset_s: seans hizası (60 dk için 9:30 = 1800 sn)."""
    step = minutes * 60
    out: Dict[int, Dict[str, Any]] = {}
    for b in sorted(bars, key=lambda x: x["t"]):
        start = int((b["t"] - offset_s) // step) * step + offset_s
        cur = out.get(start)
        if cur is None:
            out[start] = {"t": start, "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"], "v": b.get("v", 0)}
        else:
            cur["h"], cur["l"], cur["c"] = max(cur["h"], b["h"]), min(cur["l"], b["l"]), b["c"]
            cur["v"] = cur.get("v", 0) + b.get("v", 0)
    return [out[k] for k in sorted(out)]


def layer(bars: Sequence[Dict[str, Any]], minutes: int, now: float) -> Optional[Dict[str, float]]:
    """Bir zaman diliminin göstergeleri; yetersiz mum ya da bayat son mum -> None (o katman ezilmez)."""
    if len(bars) < MIN_BARS:
        return None
    if now - (bars[-1]["t"] + minutes * 60) > MAX_BAR_AGE_S.get(minutes, 20 * 60.0):
        return None
    cl = [b["c"] for b in bars]
    rsi = rsi_wilder(cl)
    m = macd_lines(cl)
    if rsi is None or m is None:
        return None
    return {"rsi": rsi, "macd": m[0], "signal": m[1], "ema20": ema(cl, 20)[-1], "ema50": ema(cl, 50)[-1]}


def plausible(fresh: Dict[str, float], tv_rsi: Any) -> bool:
    """TradingView RSI'sı varsa taze RSI ondan aşırı uzakta olmamalı (IEX mum hatası / eksik veri kalkanı). TV yoksa kabul."""
    try:
        return abs(float(fresh["rsi"]) - float(tv_rsi)) <= RSI_MAX_DIFF
    except (TypeError, ValueError):
        return True


def apply_overlay(vals: Sequence[Any], l15: Optional[Dict[str, float]], l60: Optional[Dict[str, float]]) -> Tuple[List[Any], List[str]]:
    """vals'ın KOPYASINI döndürür: geçerli katmanların alanları taze değerle değişir. (kopya, değişen alan adları)."""
    out = list(vals)
    done: List[str] = []
    for tag, lay, idx in (("15", l15, IDX_15), ("60", l60, IDX_60)):
        if not lay or max(idx.values()) >= len(out):
            continue
        if not plausible(lay, out[idx["rsi"]]):
            continue
        for name, i in idx.items():
            out[i] = lay[name]
            done.append(f"{name}|{tag}")
    return out, done


# ───────────────────────── ağ + yaşam döngüsü ─────────────────────────
def _regular_minute(t: float) -> bool:
    """Epoch saniye ABD ANA SEANSINDA mı (09:30 ET - kapanış; erken kapanışta 13:00)? Pre/post mumlar TradingView'in ana seans serisiyle eşleşmez."""
    from datetime import datetime, timezone
    from services.risk_engine.market_hours import to_eastern, us_early_close_days
    e = to_eastern(datetime.fromtimestamp(t, timezone.utc))
    close_m = 13 * 60 if e.date() in us_early_close_days(e.year) else 16 * 60
    m = e.hour * 60 + e.minute
    return 9 * 60 + 30 <= m < close_m


def build_layers(hist_15: Sequence[Dict[str, Any]], live_1m: Sequence[Dict[str, Any]], now: float) -> Dict[str, Optional[Dict[str, float]]]:
    """Tamamlanmış 15 dk ana seans mumları + 1 dk mumlardan (oluşmakta olan mum dahil) iki katman. Aynı başlangıçta tamamlanmış mum kazanır."""
    merged: Dict[int, Dict[str, Any]] = {int(b["t"]): b for b in resample([b for b in live_1m if _regular_minute(b["t"])], 15)}
    for b in hist_15:
        if b["t"] + 900 <= now and _regular_minute(b["t"]):
            merged[int(b["t"])] = b
    bars15 = [merged[k] for k in sorted(merged)]
    return {"l15": layer(bars15, 15, now), "l60": layer(resample(bars15, 60, offset_s=1800), 60, now)}


class AlpacaBars:
    """Alpaca veri API'si (IEX), sayfalamalı ve zaman aşımlı. Hata istisna fırlatır; çağıran yutar (TradingView değeri kalır)."""

    def __init__(self, key: str, secret: str, client: Any = None):
        import httpx
        self._h = {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}
        self._c = client or httpx.Client(timeout=8.0, trust_env=False)

    def bars(self, symbols: Sequence[str], timeframe: str, start_epoch: float, max_pages: int = 8) -> Dict[str, List[Dict[str, Any]]]:
        from datetime import datetime, timezone
        out: Dict[str, List[Dict[str, Any]]] = {s: [] for s in symbols}
        tok = None
        for _ in range(max_pages):
            p = {"symbols": ",".join(symbols), "timeframe": timeframe, "feed": "iex", "adjustment": "raw", "limit": 10000,
                 "start": datetime.fromtimestamp(start_epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
            if tok:
                p["page_token"] = tok
            r = self._c.get(BARS_URL, params=p, headers=self._h)
            r.raise_for_status()
            js = r.json()
            for sym, rows in (js.get("bars") or {}).items():
                for b in rows:
                    out.setdefault(sym, []).append({"t": int(datetime.fromisoformat(b["t"].replace("Z", "+00:00")).timestamp()),
                                                    "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"], "v": b.get("v", 0)})
            tok = js.get("next_page_token")
            if not tok:
                break
        return out


def _health_beat(ok: bool) -> None:
    """Veri akışı sağlığı (services/engine/feed_health): başarılı tur = canlı; hata = ardışık hata sayacı."""
    try:
        from services.engine.feed_health import feed_health
        feed_health.beat("NASDAQ_FRESH", ok)
    except Exception:
        pass


class NasdaqFresh:
    def __init__(self, fetcher: Any, session_fn: Any = None):
        self.f = fetcher
        self._session = session_fn
        self.symbols: List[str] = []
        self.layers: Dict[str, Dict[str, Any]] = {}
        self._hist: Dict[str, List[Dict[str, Any]]] = {}
        self._hist_ts = 0.0
        self._hist_syms: Tuple[str, ...] = ()
        self.last_error = ""
        self.last_step_ts = 0.0
        self.applied_total = 0

    def set_symbols(self, symbols: Sequence[str]) -> None:
        self.symbols = sorted({str(s).upper() for s in symbols if s})

    def _regular_now(self, now: float) -> bool:
        from datetime import datetime, timezone
        fn = self._session
        if fn is None:
            from services.risk_engine.market_hours import get_us_session as fn
        return fn(datetime.fromtimestamp(now, timezone.utc)).get("session") == "REGULAR"

    def step(self, now: float) -> str:
        """Bir yenileme turu. Dönen: 'closed' | 'idle' | 'ok'. İstisnalar çağırana gider (iş parçacığı yutar)."""
        syms = list(self.symbols)
        if not syms:
            return "idle"
        if not self._regular_now(now):
            self.layers = {}                      # seans dışı: eski katman kalmasın, TradingView değeri aynen
            return "closed"
        if now - self._hist_ts > HIST_TTL_S or tuple(syms) != self._hist_syms:
            self._hist = self.f.bars(syms, "15Min", now - HIST_DAYS * 86400)
            self._hist_ts, self._hist_syms = now, tuple(syms)
        live = self.f.bars(syms, "1Min", now - LIVE_WINDOW_S)
        fresh: Dict[str, Dict[str, Any]] = {}
        for s in syms:
            lay = build_layers(self._hist.get(s, []), live.get(s, []), now)
            if lay["l15"] or lay["l60"]:
                fresh[s] = {**lay, "ts": now}
        self.layers = fresh
        self.last_step_ts, self.last_error = now, ""
        return "ok"

    def apply(self, sym: str, vals: Sequence[Any], now: float) -> Tuple[List[Any], List[str]]:
        e = self.layers.get(str(sym).upper())
        if not e or now - e["ts"] > LAYER_TTL_S:
            return list(vals), []
        out, done = apply_overlay(vals, e.get("l15"), e.get("l60"))
        if done:
            self.applied_total += 1
        return out, done

    def snapshot(self) -> Dict[str, Any]:
        return {"symbols": len(self.symbols), "layers": len(self.layers), "last_step_ts": self.last_step_ts,
                "last_error": self.last_error, "applied_total": self.applied_total}

    def run_forever(self) -> None:
        from core.logger import logger
        last_warn = 0.0
        while True:
            now = time.time()
            try:
                if self.step(now) == "ok":
                    _health_beat(True)
            except Exception as e:                       # ağ/format hatası: TradingView değeri kalır; kısa aralıkla tekrar denenir
                _health_beat(False)
                self.last_error = f"{type(e).__name__}: {str(e)[:120]}"
                if now - last_warn > 300:
                    last_warn = now
                    logger.warning(f"[NASDAQ TAZE GÖSTERGE] {self.last_error}")
            time.sleep(LIVE_EVERY_S)


_instance: Optional[NasdaqFresh] = None


def get_nasdaq_fresh() -> Optional[NasdaqFresh]:
    """Tekil örnek; ayar kapalıysa ya da Alpaca anahtarı yoksa None (kaynak TradingView aynen). İş parçacığı ilk çağrıda başlar."""
    global _instance
    if _instance is not None:
        return _instance
    try:
        import threading
        from core.config import settings
        if not getattr(settings, "nasdaq_fresh_enabled", True):
            return None
        key, sec = (settings.alpaca_api_key or "").strip(), (settings.alpaca_secret_key or "").strip()
        if not key or not sec:
            return None
        _instance = NasdaqFresh(AlpacaBars(key, sec))
        threading.Thread(target=_instance.run_forever, daemon=True, name="NasdaqFresh").start()
    except Exception:
        return None
    return _instance
