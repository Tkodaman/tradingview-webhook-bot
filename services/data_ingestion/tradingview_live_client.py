"""
TradingView Canlı Piyasa ve Değerleme İstemcisi
TradingView'ın resmi veri sunucularından anlık gerçek fiyat, 12 indikatör,
hacim ve değerleme metriklerini doğrudan çeker.
"""

import httpx
import time
from typing import Dict, Any, List, Optional
from core.logger import logger
from services.data_ingestion.asset_universe_manager import asset_universe_manager
from services.data_ingestion.nasdaq_fresh import get_nasdaq_fresh
from services.engine.feed_health import feed_health

# [R12] Zaman dilimine özel ham veriler (ORTALAMA ALINMAZ): mikro 5m/15m, ara 1h, makro 4h/günlük. Mevcut sütunların SONUNA eklenir.
VOL_D_IDX = 16   # columns_mtf içinde 'Volatility.M' (NASDAQ listesi columns_mtf ile başlar -> aynı indeks).
# Eskiden 'Volatility.D|15' idi: TradingView bu ek için HER ZAMAN null döndürür. 'Volatility.D' ise BUGÜNÜN aralığıdır (pompa kendi
# sınırını genişletirdi: STRK günlük %37.5 / aylık %19.5). Aylık ortalama günlük oynaklık = varlığın TİPİK davranışı.



def _price_prec(price_val: float) -> int:
    """En az 6 anlamlı basamak. Eski kural (>=1$ -> 2 hane, <1$ -> 4 hane) XRP 1.34'te tik adımını %0.75, GRT 0.025'te %4 yapıyordu:
    kâr kilidi / stop çözünürlüğün altında kalıyor, kaba tikli gölge işlemlerin yarısı tam %0.00 ile kapanıyordu."""
    import math
    if price_val <= 0:
        return 8
    return max(2, 5 - int(math.floor(math.log10(price_val))))

def _vol_d(vals):
    """Varlığın tipik günlük oynaklığı (% , aylık ortalama). Eksik / sıfır / NaN -> None (uydurma yok; dinamik bant ölçeği 1.0'a düşer)."""
    try:
        v = float(vals[VOL_D_IDX])
    except (TypeError, ValueError, IndexError):
        return None
    return round(v, 4) if v == v and 0.0 < v < 400.0 else None


MTF_EXTRA_COLUMNS = [
    "RSI|5", "ChaikinMoneyFlow|5", "relative_volume_intraday|5",                                   # mikro (5m): RSI, CMF, zaman-düzeltmeli göreli hacim
    "RSI|240", "ChaikinMoneyFlow|240", "EMA200|240", "ADX|240",                                    # makro (4h)
    "RSI", "ChaikinMoneyFlow", "EMA200", "ADX", "relative_volume_10d_calc",                        # makro (günlük; sonek yok = 1D)
    "change|60", "change|240",                                                                     # İVME: son 1s / 4s fiyat değişimi % (erken-teşhis: zaten ivmelenmiş mi?)
]


# market_hours_validator ana seansı "REGULAR" döndürür; istemci eskiden yalnız "RTH" bekliyordu -> BIST'te (ve NASDAQ ana seansında)
# hacim oranı HEP None, tüm satırlar DATA_BLOCKED / güven %0.0 oluyordu. Ayrıca market_hours "is_open" GİRİŞ iznidir: açılışın ilk 30 dk'sı
# ve kapanışın son 30 dk'sı is_open=False/session=REGULAR döner -> tüm piyasa 'seans dışı' sanılıp kör oluyordu. Ölçüm seansa bakar, girişe değil.
_RTH_SESSIONS = ("RTH", "REGULAR")


def _settle(fut, name: str, timeout: float = 12.0):
    """Tek piyasanın paralel isteğini topla: hata/zaman aşımında None döner (o piyasa önbellekle devam eder), diğerlerini etkilemez."""
    try:
        return fut.result(timeout=timeout)
    except Exception as e:
        logger.warning(f"[TRADINGVIEW {name} FETCH WARN] {type(e).__name__}: {str(e)[:120]}")
        return None


class TradingViewLiveClient:
    def __init__(self):
        self.last_fetch_time: float = 0.0
        self._backoff_until: float = 0.0     # 429 sonrası geri çekilme (eskiden last_fetch_time=now ile ezilip etkisiz kalıyordu)
        self.cache_ttl_seconds: float = 6.0  # 6 saniyelik stabil önbellek (sıfır darboğaz)
        self.cached_us_data: Dict[str, Any] = {}
        self.cached_tr_data: Dict[str, Any] = {}
        self.cached_crypto_data: Dict[str, Any] = {}
        # === YENİ: Higher-High proxy için onceki tick high'lari sakla ===
        self._prev_highs: Dict[str, float] = {}  # sym -> onceki high
        
        import httpx
        # Global ve kalıcı bir HTTP istemcisi (Connection limit & DNS timeout hatalarını engeller)
        self.http_client = httpx.Client(timeout=20.0, trust_env=False)

    def _parse_mtf_row(self, clean_sym: str, raw_sym: str, market: str, vals: List[Any], now: float, is_rth: bool, benchmark_change: float) -> Optional[Dict[str, Any]]:
        import time
        if len(vals) < 37: return None
        price_val = float(vals[1] or 0.0)
        if price_val <= 0.0: return None
        prec = _price_prec(price_val)
        price = round(price_val, prec)
        chg = round(float(vals[2] or 0.0), 2)
        
        high_15, low_15 = round(float(vals[3] or price), prec), round(float(vals[4] or price), prec)
        vol_15 = float(vals[5] or 0)
        rsi_15_v = vals[6]; rsi_15 = float(rsi_15_v) if rsi_15_v is not None else 50.0
        macd_15 = float(vals[7] or 0.0)
        ema20_15, ema50_15, ema200_15 = float(vals[9] or price), float(vals[10] or price), float(vals[11] or price)
        atr_15, vwap_15 = float(vals[12] or 0.0), float(vals[13] or price)
        stoch_15 = vals[14]; stoch_k_15 = float(stoch_15) if stoch_15 is not None else 50.0
        adx_15 = vals[15]; adx_15_val = float(adx_15) if adx_15 is not None else 20.0
        vol_avg_15 = float(vals[17] if len(vals) > 17 and vals[17] else vol_15)
        cmf_15 = float(vals[18] if len(vals) > 18 and vals[18] else 0.0)
        # Yeni Eklenen Elite Sentinel Kolonları (15m)
        bb_upper_15 = float(vals[20] if len(vals) > 20 and vals[20] else price)
        bb_lower_15 = float(vals[21] if len(vals) > 21 and vals[21] else price)
        cci_15 = float(vals[22] if len(vals) > 22 and vals[22] else 0.0)
        pivot_s1_15 = float(vals[23] if len(vals) > 23 and vals[23] else 0.0)
        
        # 60m Dilimi (Önceden index 20'den başlıyordu, şimdi 24'ten başlıyor)
        high_60, low_60 = round(float(vals[24] if len(vals) > 24 and vals[24] else price), prec), round(float(vals[25] if len(vals) > 25 and vals[25] else price), prec)
        vol_60 = float(vals[26] if len(vals) > 26 and vals[26] else 0)
        rsi_60_v = vals[27] if len(vals) > 27 else None; rsi_60 = float(rsi_60_v) if rsi_60_v is not None else 50.0
        macd_60 = float(vals[28] if len(vals) > 28 and vals[28] else 0.0)
        ema20_60, ema50_60, ema200_60 = float(vals[30] if len(vals) > 30 and vals[30] else price), float(vals[31] if len(vals) > 31 and vals[31] else price), float(vals[32] if len(vals) > 32 and vals[32] else price)
        atr_60 = float(vals[33] if len(vals) > 33 and vals[33] else 0.0)
        stoch_60 = vals[35] if len(vals) > 35 else None; stoch_k_60 = float(stoch_60) if stoch_60 is not None else 50.0
        adx_60 = vals[36] if len(vals) > 36 else None; adx_60_val = float(adx_60) if adx_60 is not None else 20.0
        vol_avg_60 = float(vals[38] if len(vals) > 38 and vals[38] else vol_60)
        cmf_60 = float(vals[39] if len(vals) > 39 and vals[39] else 0.0)
        open_60 = round(float(vals[40] if len(vals) > 40 and vals[40] else price), prec)
        
        # Yeni Eklenen Elite Sentinel Kolonları (60m)
        bb_upper_60 = float(vals[41] if len(vals) > 41 and vals[41] else price)
        bb_lower_60 = float(vals[42] if len(vals) > 42 and vals[42] else price)
        cci_60 = float(vals[43] if len(vals) > 43 and vals[43] else 0.0)
        pivot_s1_60 = float(vals[44] if len(vals) > 44 and vals[44] else 0.0)

        rsi_blended = round((rsi_15 * 0.4) + (rsi_60 * 0.6), 2)
        macd_blended = round((macd_15 * 0.4) + (macd_60 * 0.6), 2)
        stoch_k_blended = round((stoch_k_15 * 0.4) + (stoch_k_60 * 0.6), 2)
        adx_blended = round((adx_15_val * 0.4) + (adx_60_val * 0.6), 2)
        cmf_blended = round((cmf_15 * 0.4) + (cmf_60 * 0.6), 3)
        atr_blended = (atr_15 * 0.4) + (atr_60 * 0.6)
        ema_golden_cross = (ema20_15 > ema50_15 and ema50_15 > ema200_15) or (ema20_60 > ema50_60 and ema50_60 > ema200_60)
        
        # Elite Sentinel Blends
        cci_blended = round((cci_15 * 0.4) + (cci_60 * 0.6), 2)
        bb_width_blended = round((((bb_upper_15 - bb_lower_15) / price) * 0.4) + (((bb_upper_60 - bb_lower_60) / price) * 0.6), 4) if price > 0 else 0
        pivot_dist = abs(price - pivot_s1_15) / price if price > 0 else 1.0
        bb_dist = abs(price - bb_lower_15) / price if price > 0 else 1.0
        lux_support_dist = round(min(pivot_dist, bb_dist), 4)

        candle_start_15 = (int(now) // 900) * 900
        seconds_in_candle_15 = int(now) - candle_start_15
        effective_seconds_15 = max(seconds_in_candle_15, 30)
        if market != "CRYPTO" and not is_rth: vol_ratio_15 = 1.0
        else:
            adj_vol_avg_15 = vol_avg_15 * (effective_seconds_15 / 900.0)
            raw_vr_15 = vol_15 / adj_vol_avg_15 if adj_vol_avg_15 > 0 else 1.0
            if seconds_in_candle_15 < 300:
                df = (300 - seconds_in_candle_15) / 300.0
                raw_vr_15 = (raw_vr_15 * (1 - df)) + (1.0 * df)
            vol_ratio_15 = raw_vr_15

        candle_start_60 = (int(now) // 3600) * 3600
        seconds_in_candle_60 = int(now) - candle_start_60
        effective_seconds_60 = max(seconds_in_candle_60, 60)
        if market != "CRYPTO" and not is_rth: vol_ratio_60 = 1.0
        else:
            adj_vol_avg_60 = vol_avg_60 * (effective_seconds_60 / 3600.0)
            raw_vr_60 = vol_60 / adj_vol_avg_60 if adj_vol_avg_60 > 0 else 1.0
            if seconds_in_candle_60 < 900:
                df = (900 - seconds_in_candle_60) / 900.0
                raw_vr_60 = (raw_vr_60 * (1 - df)) + (1.0 * df)
            vol_ratio_60 = raw_vr_60

        vol_ratio_blended = round((vol_ratio_15 * 0.4) + (vol_ratio_60 * 0.6), 2)
        vol_ratio_blended = min(vol_ratio_blended, 5.0)

        prev_high = self._prev_highs.get(clean_sym, 0.0)
        self._prev_highs[clean_sym] = high_60

        bid_ask_proxy = round(min(max((vol_ratio_blended or 1.0) / 3.0, 0.0), 1.0), 3)

        supertrend_proxy = ((high_60 + low_60) / 2) - (3 * atr_blended)
        supertrend_bullish = price > supertrend_proxy

        return {
            "symbol": clean_sym,
            "ticker": raw_sym,
            "market": market,
            "price": price,
            "change_pct": chg,
            "high": high_60,
            "low": low_60,
            "volume": vol_15,
            "rsi": rsi_blended,
            "macd": macd_blended,
            "ema_golden_cross": ema_golden_cross,
            "vwap": vwap_15,
            "vwap_bullish": price >= vwap_15,
            "stoch_k": stoch_k_blended,
            "adx": adx_blended,
            "volume_ratio": vol_ratio_blended,
            "atr_pct": round((atr_blended / price) * 100.0, 2) if price > 0 else 1.5,
            "cmf": cmf_blended,
            "rs_score": round(chg - benchmark_change, 2),
            "supertrend_bullish": supertrend_bullish,
            "candle_open": open_60,
            "candle_high": high_60,
            "candle_low":  low_60,
            "prev_high_1": prev_high,
            "bid_ask_ratio": bid_ask_proxy,
            "cci": cci_blended,
            "bb_width": bb_width_blended,
            "lux_support_dist": lux_support_dist,
            "source": "TRADINGVIEW_LIVE_SCANNER",
            "last_update": time.strftime("%H:%M:%S"),
            "last_updated_ts": now,
            "missing_fields": self._missing_indicator_fields(vals)
        }

    DATA_DELAY_MIN = 15      # NASDAQ/BIST TradingView akışı 'delayed_streaming_900' (15 dk gecikmeli): seans dakikasından düşülür

    @staticmethod
    def _session_volume_ratio(vol: float, vol_avg: float, elapsed_min: Optional[float], total_min: float,
                              fallback_rel: Optional[float]) -> Optional[float]:
        """Seans içi hacim oranı = bugünkü hacim / (10 gün ort. x geçen seans oranı). Gecikmeli veride seans yeni açıldıysa 'bugünkü hacim'
        hâlâ DÜNÜN toplamı olabilir (oran 30x çıkıyordu): ilk 20 dk'da TradingView'in zaman-düzeltmeli göreli hacmi (5 dk) kullanılır, o da
        yoksa None (uydurma yok). Üst sınır 8x (açılış hacim U-eğrisi sapması)."""
        if elapsed_min is not None and elapsed_min >= 20 and vol_avg and vol_avg > 0 and total_min > 0:
            exp = vol_avg * (min(elapsed_min, total_min) / float(total_min))
            return round(min(vol / exp, 8.0), 2) if exp > 0 else None
        return None if fallback_rel is None else round(min(max(float(fallback_rel), 0.0), 8.0), 2)

    def _session_live(self, market: str) -> bool:
        """Piyasa ana seansta mı (giriş kalkanından bağımsız)? 30 sn önbellekli; hata olursa False (dondurulmuş fiyatla örnek tutma)."""
        c = getattr(self, "_sess_cache", None)
        if c is None:
            c = self._sess_cache = {}
        hit = c.get(market)
        if hit and time.time() - hit[0] < 30.0:
            return hit[1]
        try:
            from services.risk_engine.market_hours import market_hours_validator
            live = market_hours_validator.is_market_open(market, for_exit=True)[2].get("session", "CLOSED") in _RTH_SESSIONS
        except Exception:
            live = False
        c[market] = (time.time(), live)
        return live

    def _rel_vol_fallback(self, vals: List[Any], market: str) -> Optional[float]:
        X = getattr(self, "_mtf_off", {}).get(market)
        try:
            v = vals[X + 2] if X is not None else None
            return None if v is None else float(v)
        except (IndexError, TypeError, ValueError):
            return None

    def _mtf(self, vals: List[Any], price: float, market: str, sym: Optional[str] = None) -> Dict[str, Optional[float]]:
        """Zaman dilimine özel ham özellikler (4h/günlük/5m dahil). Eksik değer None (uydurma yok)."""
        X = getattr(self, "_mtf_off", {}).get(market)

        def g(i):
            try:
                v = vals[i]
                return None if v is None else float(v)
            except (IndexError, TypeError, ValueError):
                return None

        def dist(px, ema_):
            return None if (not px or not ema_) else (px / ema_ - 1.0) * 100.0

        m60, s60 = g(28), g(29)
        out: Dict[str, Optional[float]] = {
            "rsi_15": g(6), "cmf_15": g(18), "rsi_1h": g(27), "cmf_1h": g(39),
            "macd_1h": None if (m60 is None or s60 is None or not price) else (m60 - s60) / price * 100.0,
            "dist_ema20_1h": dist(price, g(30)),
        }
        if X is not None:
            out.update({"rsi_5": g(X + 0), "cmf_5": g(X + 1), "volr_5": g(X + 2),
                        "rsi_4h": g(X + 3), "cmf_4h": g(X + 4), "dist_ema200_4h": dist(price, g(X + 5)), "adx_4h": g(X + 6),
                        "rsi_1d": g(X + 7), "cmf_1d": g(X + 8), "dist_ema200_1d": dist(price, g(X + 9)), "adx_1d": g(X + 10), "volr_1d": g(X + 11),
                        "chg_1h": g(X + 12), "chg_4h": None})
            # TradingView `change|240` = `change|60` (doğrulandı): 4 saatlik değişim GERÇEK fiyat serisinden (rise_tracker) hesaplanır.
            # Seri yetmezse None (uydurma yok; eksik ufuk kapılarca atlanır). 2 saatlik değişim 'kaçırılan yükselen' şeridi içindir.
            if sym:
                try:
                    from services.engine.rise_tracker import rise_tracker as _rt
                    if market == "CRYPTO":
                        _rn = time.time()
                    elif self._session_live(market):
                        _rn = time.time() - self.DATA_DELAY_MIN * 60.0     # NASDAQ/BIST fiyatı 15 dk gecikmeli: örnek gerçek zamanına damgalanır
                    else:
                        _rn = None                                          # seans dışı: fiyat dondurulmuş, örnek EKLENMEZ, değişim ölçülemez
                    if _rn is not None:
                        _rt.observe(sym, price, now=_rn)
                        _rt.request_backfill(sym)
                        out["chg_4h"] = _rt.change(sym, 240, price, _rn)
                        out["chg_2h"] = _rt.change(sym, 120, price, _rn)
                        if out.get("chg_1h") is None:
                            out["chg_1h"] = _rt.change(sym, 60, price, _rn)
                except Exception:
                    pass
        return {k: (None if v is None else round(v, 5)) for k, v in out.items()}

    @staticmethod
    def _honest(row: Dict[str, Any], vals: List[Any], market: str) -> None:
        """SAHTE VERİ YOK: ham TradingView değeri yoksa varsayılan (RSI 50, CMF 0, ATR 1.5, hacim oranı 1.0 ...)
        kutuya SIZMAZ -> None ve missing_fields'a eklenir (karar kapısı DATA_BLOCKED der)."""
        def raw(i):
            return vals[i] if len(vals) > i and vals[i] is not None else None

        weights = {6: 0.30, 27: 0.35, 48: 0.35} if market == "NASDAQ" else {6: 0.40, 27: 0.60}
        avail = [(float(raw(i)), w) for i, w in weights.items() if raw(i) is not None]
        row["rsi"] = round(sum(v * w for v, w in avail) / sum(w for _, w in avail), 2) if avail else None
        if raw(7) is None:
            row["macd"] = None
        if raw(18) is None:
            row["cmf"] = None
        if not raw(12):
            row["atr_pct"] = None
        if not raw(17):
            row["volume_ratio"] = None              # ortalama hacim yok: oran ÖLÇÜLEMEZ (eskiden hacmin kendisiyle bölünüp sahte oran çıkıyordu)
        # 'bid_ask_ratio' gerçek emir defteri DEĞİLDİ: hacim oranından türetilmiş sahte vekildi (hacmi ikinci kez sayıyor,
        # 'derinlikte balina alımı' sanılıyordu). Gerçek derinlik verisi bağlı değil -> None.
        row["bid_ask_ratio"] = None
        # Akış gecikmesi gizlenmez: NASDAQ/BIST TradingView akışı 'delayed_streaming_900'. (source_timestamp 'şimdi' kalır; yaş kapısı bozulmasın.)
        row["data_delay_s"] = TradingViewLiveClient.DATA_DELAY_MIN * 60 if market in ("NASDAQ", "BIST") else 0
        absent = [k for k, v in (("rsi", row.get("rsi")), ("macd", row.get("macd")), ("cmf", row.get("cmf")),
                                  ("atr", row.get("atr_pct")), ("volume_average", row.get("volume_ratio"))) if v is None]
        row["missing_fields"] = sorted(set(row.get("missing_fields") or []) | set(absent))

    @staticmethod
    def _bb_width_of(vals: List[Any], price: float) -> Optional[float]:
        """Bollinger bant genişliği / fiyat (15m %40 + 60m %60; _parse_mtf_row ile AYNI formül; kolonlar 20/21 ve 41/42).
        Satır içi kripto/NASDAQ/BIST yolları bu alanı hiç yazmıyordu -> canlıda 166/166 satırda bb_width=0 ve sıkışma (VCP) geçmişi
        hiç birikmedi. Kolon yoksa None ('ölçülemedi'); 0 yazılmaz (0 'tam sıkışma' gibi okunur)."""
        def one(iu: int, il: int) -> Optional[float]:
            try:
                u, l_ = vals[iu], vals[il]
                if u is None or l_ is None or price <= 0 or float(u) <= float(l_):
                    return None
                return (float(u) - float(l_)) / price
            except (TypeError, ValueError, IndexError):
                return None
        b15, b60 = one(20, 21), one(41, 42)
        if b15 is not None and b60 is not None:
            return round(b15 * 0.4 + b60 * 0.6, 4)
        v = b60 if b60 is not None else b15
        return None if v is None else round(v, 4)

    @staticmethod
    def _missing_indicator_fields(values: List[Any]) -> List[str]:
        field_indexes = {
            "rsi": 6,
            "macd": 7,
            "atr": 12,
            "vwap": 13,
            "stoch_k": 14,
            "adx": 15,
            "volume_average": 17,
            "cmf": 18,
        }
        return [name for name, index in field_indexes.items() if len(values) <= index or values[index] is None]

    def fetch_live_market_data(self) -> Dict[str, Any]:
        """
        TradingView scanner API'sinden anlık gerçek NASDAQ, BIST ve KRİPTO borsa fiyatlarını ve indikatörlerini çeker.
        """
        import time
        now = time.time()
        if now < self._backoff_until or (now - self.last_fetch_time < self.cache_ttl_seconds and self.cached_us_data):
            return {**self.cached_us_data, **self.cached_tr_data, **self.cached_crypto_data}

        # MTF Ortalama (15m + 1h + 2h). Elite Sentinel Proxy verileri eklendi (BB, CCI, Pivot)
        columns_mtf = [
            "name", "close", "change", 
            "high|15", "low|15", "volume", "RSI|15", "MACD.macd|15", "MACD.signal|15", "EMA20|15", "EMA50|15", "EMA200|15", "ATR|15", "VWAP|15", "Stoch.K|15", "ADX|15", "Volatility.M", "average_volume_10d_calc", "ChaikinMoneyFlow|15", "open|15", "BB.upper|15", "BB.lower|15", "CCI20|15", "Pivot.M.Classic.S1|15",
            "high|60", "low|60", "volume|60", "RSI|60", "MACD.macd|60", "MACD.signal|60", "EMA20|60", "EMA50|60", "EMA200|60", "ATR|60", "VWAP|60", "Stoch.K|60", "ADX|60", "Volatility.D|60", "average_volume_10d_calc|60", "ChaikinMoneyFlow|60", "open|60", "BB.upper|60", "BB.lower|60", "CCI20|60", "Pivot.M.Classic.S1|60",
            "high|120", "low|120", "volume|120", "RSI|120", "MACD.macd|120", "MACD.signal|120", "EMA20|120", "EMA50|120", "EMA200|120", "ATR|120", "VWAP|120", "Stoch.K|120", "ADX|120", "Volatility.D|120", "average_volume_10d_calc|120", "ChaikinMoneyFlow|120", "open|120", "BB.upper|120", "BB.lower|120", "CCI20|120", "Pivot.M.Classic.S1|120",
            "high", "low", "open"
        ]

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "application/json"
        }

        results: Dict[str, Any] = {}

        # Dinamik hedefleri al (LLM/ML/Hacim bazlı seçilmiş aktif varlıklar)
        active_tickers = asset_universe_manager.get_active_tickers()

        # ABD/NASDAQ için Genişletilmiş Seans (Pre/Post Market) Kolonları
        self._mtf_off = {"BIST": len(columns_mtf), "CRYPTO": len(columns_mtf)}
        columns_us = columns_mtf + [
            "premarket_close", "premarket_change", "premarket_volume", 
            "postmarket_close", "postmarket_change", "postmarket_volume"
        ]

        self._mtf_off["NASDAQ"] = len(columns_us)
        # PARALEL ASENKRON AĞ ÇAĞRISI (3 Pazar Eşzamanlı Çekilir - Hız Tavan)
        import concurrent.futures
        res_us, res_tr, res_crypto = None, None, None
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
                fut_us = executor.submit(
                    self.http_client.post,
                    "https://scanner.tradingview.com/america/scan",
                    json={"symbols": {"tickers": active_tickers["NASDAQ"]}, "columns": columns_us + MTF_EXTRA_COLUMNS},
                    headers=headers
                )
                fut_tr = executor.submit(
                    self.http_client.post,
                    "https://scanner.tradingview.com/turkey/scan",
                    json={"symbols": {"tickers": active_tickers["BIST"]}, "columns": columns_mtf + MTF_EXTRA_COLUMNS},
                    headers=headers
                )
                fut_crypto = executor.submit(
                    self.http_client.post,
                    "https://scanner.tradingview.com/crypto/scan",
                    json={"symbols": {"tickers": active_tickers["CRYPTO"]}, "columns": columns_mtf + MTF_EXTRA_COLUMNS},
                    headers=headers
                )
                # Her piyasa BAĞIMSIZ toplanır: biri takılır/boş gövde dönerse diğerlerinin sonucu atılmaz (eskiden ilk istisna üçünü de düşürüyordu)
                res_us = _settle(fut_us, "US")
                res_tr = _settle(fut_tr, "BIST")
                res_crypto = _settle(fut_crypto, "CRYPTO")
                for _fh_name, _fh_res in (("TV_US", res_us), ("TV_BIST", res_tr), ("TV_CRYPTO", res_crypto)):
                    feed_health.beat(_fh_name, _fh_res is not None and getattr(_fh_res, "status_code", 0) == 200)   # veri akışı sağlığı (HTTP düzeyi)
        except Exception as net_err:
            logger.warning(f"[TRADINGVIEW PARALLEL FETCH WARN] {net_err}")

        # 1. ABD / NASDAQ Verilerini İşle
        try:
            if res_us:
                if res_us.status_code == 200:
                    data = res_us.json().get("data", [])
                    _nf = get_nasdaq_fresh()        # None: ayar kapalı / Alpaca anahtarı yok -> TradingView göstergeleri aynen
                    if _nf:
                        _nf.set_symbols([str(i.get("s", "")).split(":")[-1] for i in data])

                    # Benchmark (QQQ) değişimini bul
                    benchmark_change = 0.0
                    for item in data:
                        if item.get("s", "").endswith(":QQQ"):
                            vals = item.get("d", [])
                            if len(vals) >= 3:
                                benchmark_change = round(float(vals[2] or 0.0), 2)
                            break
                    for item in data:
                        raw_sym = item.get("s", "")
                        clean_sym = raw_sym.split(":")[-1]
                        vals = item.get("d", [])
                        _ff = []
                        if _nf:
                            vals, _ff = _nf.apply(clean_sym, vals, time.time())   # 15/60 dk RSI/MACD/EMA: Alpaca IEX mumlarından taze (seans dışı: değişmez)
                        if len(vals) >= 16:
                            price_val = float(vals[1] or 0.0)
                            if price_val <= 0.0:
                                continue
                            price = round(price_val, 2)
                            chg = round(float(vals[2] or 0.0), 2)
                            high = round(float(vals[3] or price), 2)
                            low = round(float(vals[4] or price), 2)
                            
                            # MTF Hacim ve RSI Çıkarımı
                            vol_15 = float(vals[5] or 0)
                            rsi_15_v = vals[6]; rsi_15 = float(rsi_15_v) if rsi_15_v is not None else 50.0
                            
                            vol_60 = float(vals[26] or 0) if len(vals) > 26 else vol_15
                            rsi_60_v = vals[27] if len(vals) > 27 else None; rsi_60 = float(rsi_60_v) if rsi_60_v is not None else rsi_15
                            
                            vol_120 = float(vals[47] or 0) if len(vals) > 47 else vol_60
                            rsi_120_v = vals[48] if len(vals) > 48 else None; rsi_120 = float(rsi_120_v) if rsi_120_v is not None else rsi_60
                            
                            vol = vol_15 # Uyumluluk için
                            
                            macd = round(float(vals[7] or 0.0), 2)
                            ema20 = float(vals[9] or price)
                            ema50 = float(vals[10] or price)
                            ema200 = float(vals[11] or price)
                            atr = float(vals[12] or 0.0)
                            vwap = float(vals[13] or price)
                            stoch_v = vals[14]; stoch_k = round(float(stoch_v), 2) if stoch_v is not None else None
                            adx_v = vals[15]; adx = round(float(adx_v), 2) if adx_v is not None else None
                            
                            vol_avg = float(vals[17] if len(vals) > 17 and vals[17] else vol_15)
                            
                            import time as time_mod
                            from services.risk_engine.market_hours import market_hours_validator
                            
                            status_tuple = market_hours_validator.is_market_open("NASDAQ")
                            is_open = status_tuple[0]
                            session_type = status_tuple[2].get("session", "CLOSED")
                            
                            import datetime
                            now_utc = datetime.datetime.now(datetime.timezone.utc)
                            
                            # Pre/Post Market Kolon Verileri
                            # Ek seans sütunları columns_mtf'nin SONUNA eklenir (eskiden 66-68/69-71 okunuyordu: günlük high/low/open'ı
                            # 'premarket close/change/volume' sanıp fiyatı/değişimi/hacmi bozuyordu). Taban = len(columns_mtf).
                            _xb = self._mtf_off["CRYPTO"]
                            def _xv(i):
                                try:
                                    return None if vals[_xb + i] is None else float(vals[_xb + i])
                                except (IndexError, TypeError, ValueError):
                                    return None
                            pre_close, pre_chg, pre_vol = _xv(0), _xv(1), _xv(2)
                            post_close, post_chg, post_vol = _xv(3), _xv(4), _xv(5)

                            if session_type == "PRE_MARKET":
                                if pre_close is not None and pre_close > 0:
                                    price = round(pre_close, 2)
                                if pre_chg is not None:
                                    chg = round(pre_chg, 2)
                                if pre_vol is not None and pre_vol > 0:
                                    vol = pre_vol
                                    # Pre-Market 04:00-09:30 ET (330 dk): ET saatinden hesaplanır (UTC 08:00 sabiti kışın 60 dk kayıktı).
                                    from services.risk_engine.market_hours import to_eastern
                                    _et = to_eastern(now_utc)
                                    elapsed_pre_mins = (_et.hour * 60 + _et.minute) - (4 * 60) - self.DATA_DELAY_MIN
                                    elapsed_pre_mins = max(15, min(330, elapsed_pre_mins))
                                    expected_pre_cum_vol = (vol_avg * 0.015) * (elapsed_pre_mins / 330.0)
                                    vol_ratio = round(vol / expected_pre_cum_vol, 2) if expected_pre_cum_vol > 0 else None
                                    vol_ratio = min(vol_ratio, 8.0) if vol_ratio is not None else None  # Aşırı pre-market şişmesini sınırla
                                else:
                                    vol = 0.0
                                    # Alan YOKSA (None) oran ölçülemez -> None; alan 0 ise gerçekten işlem yok -> 0.0
                                    vol_ratio = 0.0 if pre_vol is not None else None

                            elif session_type == "POST_MARKET":
                                if post_close is not None and post_close > 0:
                                    price = round(post_close, 2)
                                if post_chg is not None:
                                    chg = round(post_chg, 2)
                                if post_vol is not None and post_vol > 0:
                                    vol = post_vol
                                    # Post-Market 16:00-20:00 ET (240 dk; erken kapanışta 13:00 ET'den): ET saatinden hesaplanır.
                                    from services.risk_engine.market_hours import to_eastern, get_us_session
                                    _et = to_eastern(now_utc)
                                    _post_start = (13 if get_us_session(now_utc).get("early_close") else 16) * 60
                                    mins_since_post = (_et.hour * 60 + _et.minute) - _post_start - self.DATA_DELAY_MIN
                                    elapsed_post_mins = max(15, min(240, mins_since_post))
                                    expected_post_cum_vol = (vol_avg * 0.010) * (elapsed_post_mins / 240.0)
                                    vol_ratio = round(vol / expected_post_cum_vol, 2) if expected_post_cum_vol > 0 else None
                                    vol_ratio = min(vol_ratio, 8.0) if vol_ratio is not None else None
                                else:
                                    vol = 0.0
                                    vol_ratio = 0.0 if post_vol is not None else None   # alan yoksa ölçülemez

                            elif session_type in _RTH_SESSIONS:   # is_open DEĞİL: açılış/kapanış kalkanı (is_open=False, session=REGULAR) sırasında da hacim ÖLÇÜLÜR
                                # Seans dakikası DST'ye duyarlı (eskiden 14:30 UTC sabitti: yaz saatinde açılıştan ÖNCE negatif -> 15 dk tabanı -> 30x sahte hacim).
                                from services.risk_engine.market_hours import get_us_session
                                _us = get_us_session(now_utc)
                                _since, _to_close = _us.get("minutes_since_open"), _us.get("minutes_to_close")
                                _total = (_since + _to_close) if (_since is not None and _to_close is not None) else 390
                                elapsed_minutes = None if _since is None else _since - self.DATA_DELAY_MIN   # veri 15 dk gecikmeli: gerçek seans dakikası
                                vol_ratio = self._session_volume_ratio(vol, vol_avg, elapsed_minutes, _total, self._rel_vol_fallback(vals, "NASDAQ"))
                                expected_cumulative_vol = vol_avg * (max(15, elapsed_minutes or 15) / float(_total))
                                
                                if vol_ratio is not None and vol_ratio >= 2.5:
                                    try:
                                        from services.engine.bot_thought_stream import bot_thought_stream
                                        def _fvol(v): return f"{v/1000000:.1f}M" if v >= 1000000 else f"{v/1000:.1f}K"
                                        msg = f"Bugün seans açılalı {int(max(0, elapsed_minutes or 0))} dk oldu. Normalde {clean_sym} için {_fvol(expected_cumulative_vol)} hacim olması lazımdı, ama şu an {_fvol(vol)} var! Demek ki devasa bir kurumsal alım ({vol_ratio}x Patlama) var."
                                        bot_thought_stream.add_throttled(
                                            category="🔥 HACİM RADARI", 
                                            symbol=clean_sym, 
                                            message=msg, 
                                            level="INFO", 
                                            cooldown_sec=43200
                                        )
                                    except Exception:
                                        pass
                            else:
                                vol_ratio = None   # seans kapalı: canlı hacim oranı ÖLÇÜLEMEZ (uydurma 1.0 yok)
                                
                            # Harmanlanmış (Blended) RSI (%30 15d + %35 60d + %35 120d)
                            rsi = round((rsi_15 * 0.30) + (rsi_60 * 0.35) + (rsi_120 * 0.35), 2)
                            
                            cmf = round(float(vals[18] if len(vals) > 18 and vals[18] else 0.0), 3)
                            # === YENİ: Candle open + Higher-High proxy + Bid/Ask proxy ===
                            candle_open_val = round(float(vals[19] if len(vals) > 19 and vals[19] else price), 2)
                            prev_high = self._prev_highs.get(clean_sym, 0.0)
                            self._prev_highs[clean_sym] = high  # Bu tick'in high'ini sakla
                            # Bid/Ask proxy: hacim vs ortalama hacim oranini 0-1 araligina normalize et
                            bid_ask_proxy = round(min(max((vol_ratio or 1.0) / 3.0, 0.0), 1.0), 3) if vol_ratio else 0.5

                            # Supertrend Proxy (Multiplier=3, ATR tabanlı)
                            supertrend_proxy = ((high + low) / 2) - (3 * atr)
                            supertrend_bullish = price > supertrend_proxy

                            results[clean_sym] = {
                                "symbol": clean_sym,
                                "ticker": raw_sym,
                                "market": "NASDAQ",
                                "price": price,
                                "change_pct": chg,
                                "high": high,
                                "low": low,
                                "volume": vol,
                                "rsi": rsi,
                                "macd": macd,
                                "ema_golden_cross": (ema20 > ema50 and ema50 > ema200),
                                "vwap": vwap,
                                "vwap_bullish": price >= vwap,
                                "stoch_k": stoch_k,
                                "adx": adx,
                                "volume_ratio": vol_ratio,
                                "atr_pct": round((atr / price) * 100.0, 2) if price > 0 else 1.5,
                                "vol_d": _vol_d(vals),                       # TradingView Volatility.M: tipik günlük oynaklık % (dinamik bant birimi)
                                "cmf": cmf,
                                "rs_score": round(chg - benchmark_change, 2),
                                "supertrend_bullish": supertrend_bullish,
                                # === YENİ ALANLAR ===
                                "candle_open": candle_open_val,
                                "candle_high": high,
                                "candle_low":  low,
                                "prev_high_1": prev_high,
                                "bid_ask_ratio": bid_ask_proxy,
                                "bb_width": self._bb_width_of(vals, price),
                                "fresh_fields": _ff,                         # ezilen göstergeler (Alpaca IEX mumlarından taze); boş = TradingView değeri
                                "source": "TRADINGVIEW_LIVE_SCANNER",
                                "last_update": time.strftime("%H:%M:%S"),
                                "last_updated_ts": now,
                                "source_timestamp": now,
                                "missing_fields": self._missing_indicator_fields(vals)
                            }
                            self._honest(results[clean_sym], vals, "NASDAQ")
                            results[clean_sym]["mtf"] = self._mtf(vals, results[clean_sym]["price"], "NASDAQ", clean_sym)

                    # =======================================================
                    # KAZAN-KAZAN: ALPACA HİBRİT GERÇEK ZAMANLI (IEX) OVERRIDE
                    # 15 dakika gecikmeli TV NASDAQ fiyatlarını Alpaca'dan canlı ez.
                    # =======================================================
                    try:
                        nasdaq_syms = list(results.keys())
                        if nasdaq_syms:
                            from services.broker.factory import get_broker
                            temp_broker = get_broker('alpaca', paper=True)
                            rt_prices = temp_broker.get_realtime_prices(nasdaq_syms)
                            if rt_prices:
                                for sym, rt_data in rt_prices.items():
                                    if sym in results:
                                        new_price = rt_data.get("price", 0.0)
                                        if new_price > 0:
                                            results[sym]["price"] = new_price
                                            results[sym]["change_pct"] = rt_data.get("change_pct", results[sym]["change_pct"])
                                            
                                            # Update high/low only if Alpaca provides them and they are valid
                                            if rt_data.get("high") and rt_data["high"] > 0:
                                                results[sym]["high"] = rt_data["high"]
                                            if rt_data.get("low") and rt_data["low"] > 0:
                                                results[sym]["low"] = rt_data["low"]
                                                
                                            results[sym]["source"] = "HYBRID_ALPACA_LIVE"
                                            # Override timestamp since it's real-time now
                                            results[sym]["last_updated_ts"] = time.time()
                    except Exception as override_err:
                        import traceback
                        logger.error(f"[ALPACA OVERRIDE ERROR] {override_err}\n{traceback.format_exc()}")
                            
                    self.cached_us_data = results
                elif res_us.status_code == 429:
                    logger.warning("[TRADINGVIEW RATE LIMIT] 429 Too Many Requests (US). Dinlenmeye geçiliyor...")
                    self._backoff_until = time.time() + 15.0     # last_fetch_time sonda ezildiği için geri çekilme ayrı tutulur
                    return {**self.cached_us_data, **self.cached_tr_data, **self.cached_crypto_data}
        except Exception as e:
            logger.warning(f"[TRADINGVIEW LIVE FETCH ERROR - US]: {e}")

        # 2. BIST / Türkiye Verilerini İşle
        try:
            if res_tr:
                if res_tr.status_code == 200:
                    data = res_tr.json().get("data", [])
                    
                    # Benchmark (XU100) değişimini bul
                    benchmark_change = 0.0
                    for item in data:
                        if item.get("s", "").endswith(":XU100"):
                            vals = item.get("d", [])
                            if len(vals) >= 3:
                                benchmark_change = round(float(vals[2] or 0.0), 2)
                            break

                    for item in data:
                        raw_sym = item.get("s", "")
                        clean_sym = raw_sym.split(":")[-1]
                        vals = item.get("d", [])
                        if len(vals) >= 16:
                            price_val = float(vals[1] or 0.0)
                            if price_val <= 0.0:
                                continue
                            price = round(price_val, 2)
                            chg = round(float(vals[2] or 0.0), 2)
                            high = round(float(vals[3] or price), 2)
                            low = round(float(vals[4] or price), 2)
                            
                            # MTF Hacim ve RSI Çıkarımı
                            vol_15 = float(vals[5] or 0)
                            rsi_15_v = vals[6]; rsi_15 = float(rsi_15_v) if rsi_15_v is not None else 50.0
                            
                            vol_60 = float(vals[26] or 0) if len(vals) > 26 else vol_15
                            rsi_60_v = vals[27] if len(vals) > 27 else None; rsi_60 = float(rsi_60_v) if rsi_60_v is not None else rsi_15
                            
                            vol_120 = float(vals[47] or 0) if len(vals) > 47 else vol_60
                            rsi_120_v = vals[48] if len(vals) > 48 else None; rsi_120 = float(rsi_120_v) if rsi_120_v is not None else rsi_60
                            
                            vol = vol_15 # Uyumluluk için
                            
                            macd = round(float(vals[7] or 0.0), 2)
                            ema20 = float(vals[9] or price)
                            ema50 = float(vals[10] or price)
                            ema200 = float(vals[11] or price)
                            atr = float(vals[12] or 0.0)
                            vwap = float(vals[13] or price)
                            stoch_v = vals[14]; stoch_k = round(float(stoch_v), 2) if stoch_v is not None else None
                            adx_v = vals[15]; adx = round(float(adx_v), 2) if adx_v is not None else None
                            vol_avg = float(vals[17] if len(vals) > 17 and vals[17] else vol_15)
                            
                            import time as time_mod
                            from services.risk_engine.market_hours import market_hours_validator
                            
                            status_tuple = market_hours_validator.is_market_open("BIST")
                            is_open = status_tuple[0]
                            session_type = status_tuple[2].get("session", "CLOSED")
                            
                            if session_type in _RTH_SESSIONS:   # is_open DEĞİL (kalkan penceresinde de ölçülür)
                                import datetime
                                now_utc = datetime.datetime.utcnow()
                                
                                # BIST UTC 07:00 - 15:00 arasıdır (8 saat = 480 dakika)
                                elapsed_minutes = (now_utc.hour * 60 + now_utc.minute) - (7 * 60 + 0) - self.DATA_DELAY_MIN   # veri 15 dk gecikmeli
                                
                                # Günlük beklenen hacim (O ana kadar ki)
                                expected_cumulative_vol = vol_avg * (max(15, min(480, elapsed_minutes)) / 480.0)
                                from services.risk_engine.market_hours import BIST_HALF_DAYS as _BHD
                                _bist_total = _BHD.get((now_utc + datetime.timedelta(hours=3)).strftime("%Y-%m-%d"), 18 * 60) - 10 * 60   # arife: 150 dk
                                vol_ratio = self._session_volume_ratio(vol, vol_avg, elapsed_minutes, _bist_total, self._rel_vol_fallback(vals, "BIST"))
                                
                                if vol_ratio is not None and vol_ratio >= 2.5:
                                    try:
                                        from services.engine.bot_thought_stream import bot_thought_stream
                                        def _fvol(v): return f"{v/1000000:.1f}M" if v >= 1000000 else f"{v/1000:.1f}K"
                                        msg = f"Bugün seans açılalı {int(max(0, elapsed_minutes or 0))} dk oldu. Normalde {clean_sym} için {_fvol(expected_cumulative_vol)} lot hacim olmalıydı, ama piyasada şu an {_fvol(vol)} lot var! Demek ki devasa bir kurumsal alım ({vol_ratio}x Patlama) var."
                                        bot_thought_stream.add_throttled(
                                            category="🔥 HACİM RADARI", 
                                            symbol=clean_sym, 
                                            message=msg, 
                                            level="INFO", 
                                            cooldown_sec=43200
                                        )
                                    except Exception:
                                        pass
                            else:
                                vol_ratio = None   # seans kapalı: canlı hacim oranı ÖLÇÜLEMEZ (uydurma 1.0 yok)
                                
                            rsi = round((rsi_15 * 0.30) + (rsi_60 * 0.35) + (rsi_120 * 0.35), 2)
                            
                            cmf = round(float(vals[18] if len(vals) > 18 and vals[18] else 0.0), 3)
                            # === YENİ: Candle open + Higher-High proxy + Bid/Ask proxy ===
                            candle_open_val = round(float(vals[19] if len(vals) > 19 and vals[19] else price), 2)
                            prev_high = self._prev_highs.get(clean_sym, 0.0)
                            self._prev_highs[clean_sym] = high
                            bid_ask_proxy = round(min(max((vol_ratio or 1.0) / 3.0, 0.0), 1.0), 3) if vol_ratio else 0.5

                            # Supertrend Proxy (Multiplier=3, ATR tabanlı)
                            supertrend_proxy = ((high + low) / 2) - (3 * atr)
                            supertrend_bullish = price > supertrend_proxy

                            results[clean_sym] = {
                                "symbol": clean_sym,
                                "ticker": raw_sym,
                                "market": "BIST",
                                "price": price,
                                "change_pct": chg,
                                "high": high,
                                "low": low,
                                "volume": vol,
                                "rsi": rsi,
                                "macd": macd,
                                "ema_golden_cross": (ema20 > ema50 and ema50 > ema200),
                                "vwap": vwap,
                                "vwap_bullish": price >= vwap,
                                "stoch_k": stoch_k,
                                "adx": adx,
                                "volume_ratio": vol_ratio,
                                "atr_pct": round((atr / price) * 100.0, 2) if price > 0 else 1.5,
                                "vol_d": _vol_d(vals),                       # TradingView Volatility.M: tipik günlük oynaklık % (dinamik bant birimi)
                                "cmf": cmf,
                                "rs_score": round(chg - benchmark_change, 2),
                                "supertrend_bullish": supertrend_bullish,
                                # === YENİ ALANLAR ===
                                "candle_open": candle_open_val,
                                "candle_high": high,
                                "candle_low":  low,
                                "prev_high_1": prev_high,
                                "bid_ask_ratio": bid_ask_proxy,
                                "bb_width": self._bb_width_of(vals, price),
                                "source": "TRADINGVIEW_LIVE_SCANNER",
                                "last_update": time.strftime("%H:%M:%S"),
                                "last_updated_ts": now,
                                "source_timestamp": now,
                                "missing_fields": self._missing_indicator_fields(vals)
                            }
                            self._honest(results[clean_sym], vals, "BIST")
                            results[clean_sym]["mtf"] = self._mtf(vals, results[clean_sym]["price"], "BIST", clean_sym)
                    self.cached_tr_data = {k: v for k, v in results.items() if v["market"] == "BIST"}
                elif res_tr.status_code == 429:
                    logger.warning("[TRADINGVIEW RATE LIMIT] 429 Too Many Requests (BIST).")
                    self._backoff_until = time.time() + 15.0     # last_fetch_time sonda ezildiği için geri çekilme ayrı tutulur
        except Exception as e:
            logger.warning(f"[TRADINGVIEW LIVE FETCH ERROR - TR]: {e}")

        # 3. KRİPTO / Crypto Verilerini İşle
        try:
            if res_crypto:
                if res_crypto.status_code == 200:
                    data = res_crypto.json().get("data", [])
                    
                    # Benchmark (BTCUSDT) değişimini bul
                    benchmark_change = 0.0
                    for item in data:
                        if item.get("s", "").endswith(":BTCUSDT"):
                            vals = item.get("d", [])
                            if len(vals) >= 3:
                                benchmark_change = round(float(vals[2] or 0.0), 2)
                            break

                    for item in data:
                        raw_sym = item.get("s", "")
                        clean_sym = raw_sym.split(":")[-1]
                        
                        # KÖKTEN ÇÖZÜM: Shitcoin ve Stablecoin Çiftlerini Filtrele (HYPERFDUSD, USDC vb.)
                        if clean_sym.endswith("FDUSD") or clean_sym.endswith("USDC") or clean_sym.endswith("TUSD") or clean_sym.endswith("BUSD") or clean_sym.endswith("EUR"):
                            continue
                        if not (clean_sym.endswith("USDT") or clean_sym.endswith("TRY")):
                            continue
                        if clean_sym in ["USDCUSDT", "TUSDUSDT", "FDUSDUSDT", "BUSDUSDT", "EURUSDT", "TRYUSDT", "PAXGUSDT"]:
                            continue
                            
                        vals = item.get("d", [])
                        if len(vals) >= 16:
                            price_val = float(vals[1] or 0.0)
                            if price_val <= 0.0:
                                continue
                            prec = _price_prec(price_val)
                            price = round(price_val, prec)
                            chg = round(float(vals[2] or 0.0), 2)
                            high = round(float(vals[3] or price), prec)
                            low = round(float(vals[4] or price), prec)
                            
                            # MTF Hacim ve RSI Çıkarımı
                            vol_15 = float(vals[5] or 0)
                            rsi_15_v = vals[6]; rsi_15 = float(rsi_15_v) if rsi_15_v is not None else 50.0
                            
                            vol_60 = float(vals[26] or 0) if len(vals) > 26 else vol_15
                            rsi_60_v = vals[27] if len(vals) > 27 else None; rsi_60 = float(rsi_60_v) if rsi_60_v is not None else rsi_15
                            
                            vol = vol_15 # Uyumluluk
                            
                            macd = round(float(vals[7] or 0.0), 2)
                            ema20 = float(vals[9] or price)
                            ema50 = float(vals[10] or price)
                            ema200 = float(vals[11] or price)
                            atr = float(vals[12] or 0.0)
                            vwap = float(vals[13] or price)
                            stoch_v = vals[14]; stoch_k = round(float(stoch_v), 2) if stoch_v is not None else None
                            adx_v = vals[15]; adx = round(float(adx_v), 2) if adx_v is not None else None
                            vol_avg = float(vals[17] if len(vals) > 17 and vals[17] else vol_15)
                            
                            import datetime
                            now_utc = datetime.datetime.utcnow()
                            
                            # Kripto günde 24 saat açıktır (1440 dakika)
                            elapsed_minutes = (now_utc.hour * 60 + now_utc.minute)
                            elapsed_minutes = max(15, elapsed_minutes) # Gün başında 0'a bölme hatası olmasın diye en az 15dk
                            
                            # Günlük beklenen hacim (O ana kadar ki kümülatif)
                            expected_cumulative_vol = vol_avg * (elapsed_minutes / 1440.0)
                            vol_ratio = round(vol / expected_cumulative_vol, 2) if expected_cumulative_vol > 0 else None
                            
                            # [R7] GERÇEK Binance taker (X-Ray) verisi — sahte nötr 1.0 YOK, bayat (>120 sn) veri gizlenir,
                            # her sembol için (eski: yalnız vol_ratio>=1.25 iken). Kaynak/yaş arayüze taşınır.
                            xray_ratio = None
                            buy_vol_str = "Bilinmiyor"
                            sell_vol_str = "Bilinmiyor"
                            xray_meta = None
                            try:
                                from services.data_ingestion.xray_feed import get_xray
                                xray_meta = get_xray(clean_sym)
                                if xray_meta:
                                    xray_ratio = xray_meta["ratio"]
                                    def _fvol2(v): return f"{v/1000000:.1f}M" if v >= 1000000 else f"{v/1000:.1f}K"
                                    buy_vol_str = _fvol2(xray_meta["buy"])
                                    sell_vol_str = _fvol2(xray_meta["sell"])
                            except Exception as e:
                                logger.error(f"[X-Ray Hata] {clean_sym} okunamadı: {e}")

                            # [XR KORUMA] Gerçek taker verisi satış baskın ise AÇIK pozisyonun stop'u sıkılaşır (KAPATMA YOK).
                            if xray_meta and xray_ratio is not None and xray_ratio < 0.75:
                                try:
                                    from services.engine.xr_protect import protect
                                    from services.engine.telegram_notifier import send_telegram_alert_throttled
                                    from services.market_feed.live_stream import live_trade_manager
                                    if protect(live_trade_manager.positions, clean_sym, price, xray_ratio,
                                               xray_meta.get("window_min", 0),
                                               notify=lambda m: send_telegram_alert_throttled(m, throttle_key=f"XRPROT_{clean_sym}", cooldown_sec=300)):
                                        live_trade_manager.save_state()
                                except Exception as _pe:
                                    logger.error(f"[XR KORUMA] {clean_sym}: {_pe}")

                            # 🛡️ SEYRELTİLMİŞ MUAZZAM FIRSAT KRİTERLERİ (Anti-Spam & Likidite Kalkanı)
                            # Kullanıcı Direktifi: 'telegram bot çok fazla msj var... seyrelt, muazzam fırsatlar paylaşılmalı yükselecek olan'
                            # 1. Hacim en az 250,000 $ olmalı (0.2K gibi ölü/çöp varlıklar bildirim üretemez!)
                            # 2. Beklenen hacim en az 50,000 $ olmalı (0.0K'dan bölme sahte patlama tuzağını önler)
                            # 3. vol_ratio >= 3.0x olmalı
                            # 4. xray_ratio >= 1.20 olmalı (Net Taker Alıcı hakimiyeti!)
                            # 5. Fiyat pozitif olmalı (chg_pct > 0.0, düşen varlık patlama olamaz)
                            min_vol_threshold = 250000.0 if "USDT" in clean_sym else 500000.0
                            # TradingView kripto 'volume' BASE varlık adedidir (BTC: ~13 bin BTC). Eşikler $ cinsinden: adet x fiyat.
                            # (Eskiden adet doğrudan $ sanılıyordu: BTC/ETH için eşik hiç geçilmiyor, ucuz coinlerde birkaç dolar bile geçiyordu.)
                            _px_usd = price if "USDT" in clean_sym else 0.0
                            vol_usd = vol * _px_usd if _px_usd > 0 else vol
                            exp_usd = expected_cumulative_vol * _px_usd if _px_usd > 0 else expected_cumulative_vol
                            is_massive_opportunity = (
                                vol_ratio is not None and vol_ratio >= 3.0 and
                                vol_usd >= min_vol_threshold and
                                exp_usd >= 50000.0 and
                                xray_ratio is not None and
                                xray_ratio >= 1.20 and
                                chg > 0.0
                            )

                            if is_massive_opportunity:
                                try:
                                    from services.engine.bot_thought_stream import bot_thought_stream
                                    from services.engine.telegram_notifier import send_telegram_alert_throttled
                                    
                                    def _fvol(v): return f"{v/1000000:.1f}M" if v >= 1000000 else f"{v/1000:.1f}K"
                                    
                                    # Ölçülen şey: pencere içi taker alış/satış oranı. 'Kurumsal', 'kırılım', 'güvenli' ölçülmez -> yazılmaz.
                                    # Diğer sinyallerin (DYL podyumu, Flash) o anki durumu aynı mesajda: uyarılar birbirinden habersiz kalmasın.
                                    try:
                                        from services.engine.rank_bridge import get_row as _grow
                                        from services.engine.signal_map import context_text as _ctxt
                                        _brow = _grow(clean_sym)
                                        _ctx_line = _ctxt(_brow)
                                    except Exception:
                                        _brow, _ctx_line = None, "diğer sinyallerle karşılaştırılamadı."
                                    _strength = "güçlü alıcı üstünlüğü" if xray_ratio >= 1.5 else "alıcı üstünlüğü"
                                    ai_thought = (f"🧠 <b>[Ölçüm]:</b> Hacim {vol_ratio:.1f}x, taker alış/satış oranı {xray_ratio} ({_strength}). Alıcıların kurumsal olup olmadığı "
                                                  f"ve hareketin sürüp sürmeyeceği ölçülemez; bu tespittir, öngörü değil. Kâr kanıtı sinyal defterinde birikiyor.\n"
                                                  f"🧭 <b>[Diğer sinyaller]:</b> {_ctx_line}")
                                    tel_badge = f"🟢 [X-Ray Ratio: {xray_ratio} ({'GÜÇLÜ ' if xray_ratio >= 1.5 else ''}ALICI ÜSTÜNLÜĞÜ)]\nMarket Alım: {buy_vol_str} | Market Satım: {sell_vol_str}"
                                    try:
                                        from services.engine.signal_ledger import signal_ledger as _sl
                                        _sl.record("MUAZZAM", clean_sym, price, _brow, extra={"volume_ratio": vol_ratio, "xray_ratio": xray_ratio, "change_pct": chg})
                                    except Exception:
                                        pass

                                    xray_badge = f"<b>[X-Ray Ratio: {xray_ratio}]</b>\nMarket Alım: {buy_vol_str} | Market Satım: {sell_vol_str}"
                                        
                                    html_msg = f"⚡ MUAZZAM FIRSAT: {clean_sym} için {_fvol(vol)} hacim var ({vol_ratio:.1f}x Patlama, Değişim: +%{chg:.2f})!\n{xray_badge}\n\n{ai_thought}"
                                    tel_msg = f"🚀 🔥 <b>MUAZZAM FIRSAT ({vol_ratio:.1f}x) | {clean_sym}</b>\n\n<b>Fiyat Değişimi:</b> +%{chg:.2f}\n<b>Şu anki Hacim:</b> {_fvol(vol)}\n<b>Normal Hacim:</b> {_fvol(expected_cumulative_vol)}\n\n{tel_badge}\n\n{ai_thought}"
                                    
                                    # Dashboard için HTML bildirim
                                    bot_thought_stream.add_throttled(
                                        category="🚀 MUAZZAM FIRSAT", 
                                        symbol=clean_sym, 
                                        message=html_msg, 
                                        level="SUCCESS", 
                                        cooldown_sec=43200
                                    )
                                    # Telegram'a seyreltilmiş uyarı (12 saat cooldown ile)
                                    send_telegram_alert_throttled(tel_msg, throttle_key=f"VOL_RADAR_{clean_sym}", cooldown_sec=43200)
                                    
                                except Exception:
                                    pass
                            
                            rsi = round((rsi_15 * 0.40) + (rsi_60 * 0.60), 2)
                            
                            cmf = round(float(vals[18] if len(vals) > 18 and vals[18] else 0.0), 3)
                            # === YENİ: Candle open + Higher-High proxy + Bid/Ask proxy ===
                            candle_open_val = round(float(vals[19] if len(vals) > 19 and vals[19] else price), prec)
                            prev_high = self._prev_highs.get(clean_sym, 0.0)
                            self._prev_highs[clean_sym] = high
                            bid_ask_proxy = round(min(max((vol_ratio or 1.0) / 3.0, 0.0), 1.0), 3) if vol_ratio else 0.5

                            # Supertrend Proxy (Multiplier=3, ATR tabanlı)
                            supertrend_proxy = ((high + low) / 2) - (3 * atr)
                            supertrend_bullish = price > supertrend_proxy

                            daily_high_val = round(float(vals[66] if len(vals) > 66 and vals[66] is not None else high), prec)
                            daily_low_val = round(float(vals[67] if len(vals) > 67 and vals[67] is not None else low), prec)
                            daily_open_val = round(float(vals[68] if len(vals) > 68 and vals[68] is not None else price), prec)

                            results[clean_sym] = {
                                "symbol": clean_sym,
                                "ticker": raw_sym,
                                "market": "CRYPTO",
                                "price": price,
                                "change_pct": chg,
                                "high": daily_high_val,
                                "low": daily_low_val,
                                "daily_high": daily_high_val,
                                "daily_low": daily_low_val,
                                "daily_open": daily_open_val,
                                "volume": vol,
                                "rsi": rsi,
                                "macd": macd,
                                "ema_golden_cross": (ema20 > ema50 and ema50 > ema200),
                                "vwap": vwap,
                                "vwap_bullish": price >= vwap,
                                "stoch_k": stoch_k,
                                "adx": adx,
                                "volume_ratio": vol_ratio,
                                "xray_ratio": xray_ratio,
                                "xray_age_s": (xray_meta or {}).get("age_s"),
                                "xray_window_min": (xray_meta or {}).get("window_min"),
                                "xray_imbalance": (xray_meta or {}).get("imbalance"),
                                "xray_source": (xray_meta or {}).get("source"),
                                "atr_pct": round((atr / price) * 100.0, 2) if price > 0 else 1.5,
                                "vol_d": _vol_d(vals),                       # TradingView Volatility.M: tipik günlük oynaklık % (dinamik bant birimi)
                                "cmf": cmf,
                                "rs_score": round(chg - benchmark_change, 2),
                                "supertrend_bullish": supertrend_bullish,
                                # === YENİ ALANLAR ===
                                "candle_open": candle_open_val,
                                "candle_high": high,
                                "candle_low":  low,
                                "prev_high_1": prev_high,
                                "bid_ask_ratio": bid_ask_proxy,
                                "bb_width": self._bb_width_of(vals, price),
                                "source": "TRADINGVIEW_LIVE_SCANNER",
                                "last_update": time.strftime("%H:%M:%S"),
                                "last_updated_ts": now,
                                "source_timestamp": now,
                                "missing_fields": self._missing_indicator_fields(vals)
                            }
                            self._honest(results[clean_sym], vals, "CRYPTO")
                            results[clean_sym]["mtf"] = self._mtf(vals, results[clean_sym]["price"], "CRYPTO", clean_sym)
                    self.cached_crypto_data = {k: v for k, v in results.items() if v["market"] == "CRYPTO"}
                elif res_crypto.status_code == 429:
                    logger.warning("[TRADINGVIEW RATE LIMIT] 429 Too Many Requests (CRYPTO).")
                    self._backoff_until = time.time() + 15.0     # last_fetch_time sonda ezildiği için geri çekilme ayrı tutulur
        except Exception as e:
            logger.warning(f"[TRADINGVIEW LIVE FETCH ERROR - CRYPTO]: {e}")

        self.last_fetch_time = now
        # Kısmi sonuç = eksik piyasa olmasın: başarısız piyasanın önbelleği (kendi eski damgasıyla; yaş kapısı STALE yapar) korunur.
        return {**self.cached_us_data, **self.cached_tr_data, **self.cached_crypto_data, **results}

tradingview_live_client = TradingViewLiveClient()
