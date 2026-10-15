"""
Piyasa Çalışma Saatleri & Seans Denetleyicisi (Market Hours Validator)

Kripto (7/24), NASDAQ/NYSE (ABD seansı) ve Borsa İstanbul (BIST) AYRI AYRI değerlendirilir.

Önceki sürümün hataları (bu dosyada giderildi):
  * ABD seansı TSİ'ye "3. ay..10. ay = yaz saati" varsayımıyla çevriliyordu. ABD DST'si
    Mart'ın 2. Pazarı - Kasım'ın 1. Pazarı arasıdır; ayrıca NASDAQ bloğu 16:30-23:00 TSİ'yi
    kışın da sabit kullanıyordu (kışın gerçek seans 17:30-00:00 TSİ).
    -> Artık seans doğrudan America/New_York saatiyle hesaplanır (zoneinfo, yoksa elle DST kuralı).
  * ABD resmi tatilleri ve erken kapanış (13:00 ET) günleri hiç bilinmiyordu.
  * ".IS" uzantılı BIST sembolleri (THYAO.IS) NASDAQ sanılıyordu.
  * TRY çiftleri (BTCTRY - Binance TR) NASDAQ sanılıyordu.
  * "Piyasa kapalı mı?" ile "politika gereği yeni giriş yasak mı?" aynı kavramdı; bu yüzden
    Alpaca köprüsü, normal seansın ilk 30 dakikasını "genişletilmiş saat" sanıyordu.
    -> get_us_session() saf seans bilgisini, is_market_open() ise giriş politikasını verir.
  * Çıkış (SELL/CLOSE) emirleri de aynı kapıdan geçip engelleniyordu -> for_exit=True ile
    politika kapıları (açılış sakinleşmesi, kapanış kalkanı) çıkışlarda uygulanmaz.
"""

from datetime import datetime, timezone, timedelta, date, time as dtime
from typing import Dict, Any, Tuple, Optional

from core.markets import (
    classify_market,
    BIST_SYMBOLS as _BIST_SYMBOLS,
)

# ---------------------------------------------------------------------------
# ABD zamanı / tatil / seans yardımcıları (modül düzeyinde, test edilebilir)
# ---------------------------------------------------------------------------
try:  # tzdata yoksa (Windows'ta sık görülür) elle kurala düşeriz
    from zoneinfo import ZoneInfo
    _NY = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover - ortam bağımlı
    _NY = None


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    d = date(year, month, 1)
    offset = (weekday - d.weekday()) % 7
    return d + timedelta(days=offset + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    d = date(year + (month == 12), (month % 12) + 1, 1) - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def _easter(year: int) -> date:
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _observed(d: date, saturday_to_friday: bool = True) -> Optional[date]:
    if d.weekday() == 5:
        return d - timedelta(days=1) if saturday_to_friday else None
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def us_market_holidays(year: int) -> set:
    """NYSE/NASDAQ tam gün tatilleri."""
    hol = set()
    ny = _observed(date(year, 1, 1), saturday_to_friday=False)  # Cumartesi'ye denk gelirse tatil YOK
    if ny:
        hol.add(ny)
    hol.add(_nth_weekday(year, 1, 0, 3))            # MLK
    hol.add(_nth_weekday(year, 2, 0, 3))            # Presidents' Day
    hol.add(_easter(year) - timedelta(days=2))      # Good Friday
    hol.add(_last_weekday(year, 5, 0))              # Memorial Day
    if year >= 2022:
        jt = _observed(date(year, 6, 19))
        if jt:
            hol.add(jt)                             # Juneteenth
    hol.add(_observed(date(year, 7, 4)))            # Independence Day
    hol.add(_nth_weekday(year, 9, 0, 1))            # Labor Day
    hol.add(_nth_weekday(year, 11, 3, 4))           # Thanksgiving
    hol.add(_observed(date(year, 12, 25)))          # Christmas
    return {h for h in hol if h}


def us_early_close_days(year: int) -> set:
    """13:00 ET kapanış günleri (tatil değilse)."""
    hol = us_market_holidays(year)
    days = set()
    days.add(_nth_weekday(year, 11, 3, 4) + timedelta(days=1))   # Thanksgiving ertesi
    j3 = date(year, 7, 3)
    if j3.weekday() < 5 and date(year, 7, 4).weekday() < 5:
        days.add(j3)
    d24 = date(year, 12, 24)
    if d24.weekday() < 5:
        days.add(d24)
    return {d for d in days if d not in hol and d.weekday() < 5}


def _et_offset_hours_fallback(utc_dt: datetime) -> int:
    """tzdata yoksa: ABD DST kuralı (Mart 2. Pazar 02:00 -> Kasım 1. Pazar 02:00 yerel)."""
    y = utc_dt.year
    start_local = datetime.combine(_nth_weekday(y, 3, 6, 2), dtime(2, 0))
    end_local = datetime.combine(_nth_weekday(y, 11, 6, 1), dtime(2, 0))
    start_utc = start_local + timedelta(hours=5)   # EST -> UTC
    end_utc = end_local + timedelta(hours=4)       # EDT -> UTC
    naive = utc_dt.replace(tzinfo=None)
    return -4 if start_utc <= naive < end_utc else -5


def to_eastern(now_utc: datetime) -> datetime:
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    now_utc = now_utc.astimezone(timezone.utc)
    if _NY is not None:
        return now_utc.astimezone(_NY)
    off = _et_offset_hours_fallback(now_utc)
    return (now_utc + timedelta(hours=off)).replace(tzinfo=timezone(timedelta(hours=off)))


# BIST resmi tatil / yarım gün takvimi (kayan dini bayramlar her yıl elle güncellenmelidir; TAKVİM YOKSA hafta içi her gün açık sayılır).
# Tatilde TradingView 'volume' dünün toplamında dondurulur: eskiden saatler içinde sahte 'kurumsal alım' ve ALLOW_ENTRY üretirdi.
BIST_HOLIDAYS = {"2026-10-29"}                                         # Cumhuriyet Bayramı (2027 takvimi eklenmeli)
BIST_HALF_DAYS = {"2026-10-28": 12 * 60 + 30}                          # Cumhuriyet Bayramı arifesi: seans 12:30'da biter


def get_us_session(now_utc: Optional[datetime] = None) -> Dict[str, Any]:
    """
    Saf ABD hisse seansı bilgisi (POLİTİKA İÇERMEZ).
    session: PRE (04:00-09:30 ET) | REGULAR (09:30-16:00 ET) | POST (16:00-20:00 ET) | CLOSED
    Erken kapanış günlerinde REGULAR 13:00'te biter, POST 13:00-17:00 ET'dir.
    """
    now_utc = now_utc or datetime.now(timezone.utc)
    et = to_eastern(now_utc)
    d = et.date()
    minute = et.hour * 60 + et.minute
    info: Dict[str, Any] = {
        "session": "CLOSED", "reason": "OUTSIDE_HOURS", "holiday": False, "early_close": False,
        "et_time": et.strftime("%H:%M"), "et_date": d.isoformat(),
        "minutes_since_open": None, "minutes_to_close": None,
    }
    if d.weekday() >= 5:
        info["reason"] = "WEEKEND"
        return info
    if d in us_market_holidays(d.year):
        info["holiday"] = True
        info["reason"] = "HOLIDAY"
        return info

    early = d in us_early_close_days(d.year)
    info["early_close"] = early
    open_m = 9 * 60 + 30
    close_m = (13 * 60) if early else (16 * 60)
    pre_m = 4 * 60
    post_end = (17 * 60) if early else (20 * 60)

    if open_m <= minute < close_m:
        info.update(session="REGULAR", reason="", minutes_since_open=minute - open_m,
                    minutes_to_close=close_m - minute)
    elif pre_m <= minute < open_m:
        info.update(session="PRE", reason="")
    elif close_m <= minute < post_end:
        info.update(session="POST", reason="")
    return info


# ---------------------------------------------------------------------------
class MarketHoursValidator:
    BIST_SYMBOLS = set(_BIST_SYMBOLS)

    US_SYMBOLS = {
        "NVDA", "AAPL", "MSFT", "AMZN", "GOOGL", "GOOG", "META", "TSLA", "AVGO", "AMD",
        "COST", "NFLX", "TMUS", "ASML", "PEP", "LIN", "CSCO", "ADBE", "TXN", "QCOM",
        "AMAT", "ISRG", "CMCSA", "INTU", "AMGN", "BKNG", "HON", "VRTX", "LRCX", "PANW",
        "MU", "REGN", "ADP", "ADI", "MDLZ", "KLAC", "SNPS", "CDNS", "SBUX", "INTC",
        "GILD", "MELI", "CRWD", "PYPL", "CTAS", "CSX", "MAR", "ORLY", "ABNB", "MNST",
        "NXPI", "WDAY", "FTNT", "AEP", "ROST", "PLTR", "COIN", "MDB", "ARM", "QQQ", "SPY"
    }

    CRYPTO_SYMBOLS = {
        "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "AVAXUSDT", "DOGEUSDT", "ADAUSDT",
        "LINKUSDT", "NEARUSDT", "SUIUSDT", "PEPEUSDT", "DOTUSDT", "SHIBUSDT", "RENDERUSDT", "FETUSDT",
        "INJUSDT", "APTUSDT", "TAOUSDT", "ARBUSDT", "BTC", "ETH", "SOL", "BNB", "XRP"
    }

    # Politika sabitleri (yalnızca YENİ GİRİŞLER için)
    OPEN_COOLDOWN_MIN = 30      # seans açılışından sonraki "fırtına kalkanı"
    CLOSING_GUARD_MIN = 30      # kapanıştan önceki overnight-gap kalkanı

    @staticmethod
    def get_turkey_time() -> datetime:
        # UTC + 3 (Türkiye yıl boyu UTC+3)
        return datetime.now(timezone.utc) + timedelta(hours=3)

    @classmethod
    def get_market_type(cls, symbol: str) -> str:
        """Tek doğru kaynak: core.markets.classify_market"""
        if symbol and symbol.upper() in cls.CRYPTO_SYMBOLS:
            return "CRYPTO"
        return classify_market(symbol)

    @staticmethod
    def get_us_session(now_utc: Optional[datetime] = None) -> Dict[str, Any]:
        return get_us_session(now_utc)

    # -- Genel bakış (UI) ----------------------------------------------------
    @classmethod
    def get_market_overview(cls) -> Dict[str, Dict[str, Any]]:
        """Tüm piyasaların (CRYPTO, BIST, NASDAQ) anlık durumunu döndürür"""
        trt = cls.get_turkey_time()
        weekday = trt.weekday()
        current_time_str = trt.strftime("%H:%M")
        current_minute = trt.hour * 60 + trt.minute
        is_weekend = weekday >= 5

        bist_open = not is_weekend and (10 * 60 <= current_minute <= 18 * 60 + 5)

        from core.config import settings
        ext_enabled = getattr(settings, "alpaca_extended_hours", True)
        us = get_us_session()
        nasdaq_open = us["session"] == "REGULAR"
        nasdaq_pre = us["session"] == "PRE"
        nasdaq_post = us["session"] == "POST"
        nasdaq_is_active = nasdaq_open or (ext_enabled and (nasdaq_pre or nasdaq_post))

        if nasdaq_open:
            badge, text = "🟢 CANLI SEANS AÇIK", "ABD Normal Seans (Wall Street)"
        elif nasdaq_pre and ext_enabled:
            badge, text = "🟡 PRE-MARKET AKTİF", "Piyasa Öncesi İşlemler (Pre-Market)"
        elif nasdaq_post and ext_enabled:
            badge, text = "🟣 POST-MARKET AKTİF", "Piyasa Sonrası İşlemler (Post-Market)"
        else:
            reason = {"WEEKEND": "Hafta sonu", "HOLIDAY": "ABD resmi tatili"}.get(us["reason"], "Seans dışı")
            badge, text = "🔴 PİYASA KAPALI", reason

        return {
            "CRYPTO": {
                "market": "CRYPTO", "is_open": True,
                "status_badge": "🟢 7/24 PİYASA AÇIK",
                "session_text": "7/24 Kesintisiz Canlı Seans", "hours": "7/24",
                "trt_time": current_time_str,
            },
            "BIST": {
                "market": "BIST", "is_open": bist_open,
                "status_badge": "🟢 CANLI SEANS AÇIK" if bist_open else "🔴 PİYASA KAPALI",
                "session_text": "Hafta İçi 10:00 - 18:05 TSİ" if bist_open else "Seans Dışı (Hafta İçi 10:00 - 18:05 TSİ)",
                "hours": "10:00 - 18:05 TSİ", "trt_time": current_time_str,
            },
            "NASDAQ": {
                "market": "NASDAQ", "is_open": nasdaq_is_active,
                "is_pre_market": nasdaq_pre, "is_post_market": nasdaq_post,
                "status_badge": badge, "session_text": text,
                "hours": "09:30 - 16:00 ET (TSİ karşılığı DST'ye göre 16:30-23:00 / 17:30-00:00)",
                "et_time": us["et_time"], "early_close": us["early_close"], "trt_time": current_time_str,
            },
        }

    @classmethod
    def is_nasdaq_opening_gap_phase(cls, symbol: str, now: Optional[datetime] = None) -> bool:
        """Normal seansın ilk 20 dakikası (yüksek volatilite/gap)."""
        if cls.get_market_type(symbol) != "NASDAQ":
            return False
        s = get_us_session(now)
        return s["session"] == "REGULAR" and s["minutes_since_open"] is not None and s["minutes_since_open"] <= 20

    @classmethod
    def is_nasdaq_closing_soon(cls, symbol: str, now: Optional[datetime] = None) -> bool:
        """Kapanışa 30 dk ve altı kaldı (overnight gap riski)."""
        if cls.get_market_type(symbol) != "NASDAQ":
            return False
        s = get_us_session(now)
        return s["session"] == "REGULAR" and s["minutes_to_close"] is not None and s["minutes_to_close"] <= cls.CLOSING_GUARD_MIN

    # -- Ana kapı -------------------------------------------------------------
    @classmethod
    def is_market_open(cls, symbol: str, now: Optional[datetime] = None,
                       for_exit: bool = False) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Dönüş: (is_open, mesaj, detay)
          is_open  : bu sembol için ŞU AN işlem gönderilebilir mi?
          for_exit : True ise (SELL/CLOSE) giriş politikası kapıları uygulanmaz; yalnızca
                     piyasa hiç açık değilse False döner (Alpaca emri açılışa kuyruklar).
        """
        market = cls.get_market_type(symbol)
        now_utc = (now or datetime.now(timezone.utc))
        if now_utc.tzinfo is None:
            now_utc = now_utc.replace(tzinfo=timezone.utc)
        trt = now_utc.astimezone(timezone.utc) + timedelta(hours=3)
        weekday = trt.weekday()
        current_time_str = trt.strftime("%H:%M")
        current_minute = trt.hour * 60 + trt.minute

        # 1. KRİPTO — 7/24
        if market == "CRYPTO":
            return True, "🟢 Kripto Piyasası 7/24 Açık", {
                "market": "CRYPTO", "is_open": True, "session": "REGULAR", "trt_time": current_time_str}

        # 2. BIST — hafta içi 10:00-18:05 TSİ (yalnızca simülasyon)
        if market == "BIST":
            if weekday >= 5:
                return False, "🔴 PİYASA KAPALI: Hafta sonu.", {
                    "market": "BIST", "is_open": False, "reason": "WEEKEND", "session": "CLOSED", "trt_time": current_time_str}
            _d = trt.strftime("%Y-%m-%d")
            if _d in BIST_HOLIDAYS:
                return False, "🔴 BIST KAPALI: Resmi tatil.", {
                    "market": "BIST", "is_open": False, "reason": "HOLIDAY", "session": "CLOSED", "trt_time": current_time_str}
            _bist_close = BIST_HALF_DAYS.get(_d, 18 * 60 + 5)
            if not (10 * 60 <= current_minute <= _bist_close):
                return False, f"🔴 BIST KAPALI: Seans dışı (10:00-18:05 TSİ). Şu an: {current_time_str} TSİ", {
                    "market": "BIST", "is_open": False, "reason": "OUTSIDE_HOURS", "session": "CLOSED", "trt_time": current_time_str}
            if not for_exit and current_minute < 10 * 60 + 30:
                rem = (10 * 60 + 30) - current_minute
                return False, f"🛑 FIRTINA KALKANI: BIST açılışının ilk 30 dakikası. Kalan: {rem} dk.", {
                    "market": "BIST", "is_open": False, "reason": "SESSION_OPEN_COOLDOWN", "session": "REGULAR", "trt_time": current_time_str}
            return True, f"🟢 BIST Seansı Açık ({current_time_str} TSİ)", {
                "market": "BIST", "is_open": True, "session": "REGULAR", "trt_time": current_time_str}

        # 3. ABD (NASDAQ/NYSE) — America/New_York saatiyle
        us = get_us_session(now_utc)
        base = {"market": "NASDAQ", "trt_time": current_time_str, "et_time": us["et_time"],
                "early_close": us["early_close"]}
        sess = us["session"]

        if sess == "CLOSED":
            reason = us["reason"] or "OUTSIDE_HOURS"
            label = {"WEEKEND": "Hafta sonu", "HOLIDAY": "ABD resmi tatili"}.get(reason, "Seans dışı")
            return False, f"🔴 NASDAQ KAPALI: {label}. ET: {us['et_time']} / TSİ: {current_time_str}", {
                **base, "is_open": False, "reason": reason, "session": "CLOSED"}

        if sess == "REGULAR":
            if not for_exit:
                since = us["minutes_since_open"]
                if since < cls.OPEN_COOLDOWN_MIN:
                    rem = cls.OPEN_COOLDOWN_MIN - since
                    return False, (f"🛑 FIRTINA KALKANI: ABD açılışının ilk {cls.OPEN_COOLDOWN_MIN} dakikası "
                                   f"(yön teyidi bekleniyor). Kalan: {rem} dk."), {
                        **base, "is_open": False, "reason": "SESSION_OPEN_COOLDOWN", "session": "REGULAR"}
                to_close = us["minutes_to_close"]
                if to_close <= cls.CLOSING_GUARD_MIN:
                    return False, (f"[KAPANIŞ GAP KALKANI] Kapanışa {to_close} dk kaldı. "
                                   f"Overnight gap riskine karşı yeni alım yasak."), {
                        **base, "is_open": False, "reason": "CLOSING_GAP_PROTECTION", "session": "REGULAR",
                        "minutes_to_close": to_close}
            return True, f"🟢 NASDAQ / ABD Seansı Açık ({current_time_str} TSİ)", {
                **base, "is_open": True, "session": "REGULAR"}

        # PRE / POST
        from core.config import settings
        ext_enabled = getattr(settings, "alpaca_extended_hours", True)
        label = "Pre-Market" if sess == "PRE" else "Post-Market"
        if ext_enabled or for_exit:
            return True, f"🟡 NASDAQ {label} (genişletilmiş saat işlemlerine açık) ({current_time_str} TSİ)", {
                **base, "is_open": True, "session": f"{sess}_MARKET"}
        return False, f"🟡 NASDAQ {label} açık ancak otonom işlemlere kapalı ({current_time_str} TSİ)", {
            **base, "is_open": False, "reason": "EXTENDED_HOURS_DISABLED", "session": f"{sess}_MARKET"}


market_hours_validator = MarketHoursValidator()
