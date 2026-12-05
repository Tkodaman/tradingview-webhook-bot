from core.logger import logger
import os
import time
import asyncio
from fastapi import APIRouter
from services.data_ingestion.tradingview_live_client import tradingview_live_client
from services.risk_engine.market_hours import market_hours_validator
from services.market_feed.live_stream import live_trade_manager
from services.risk_engine.fakeout_guard import fakeout_guard
import subprocess
import threading

router = APIRouter()
rsi_history = {}
_macro_voice_state = {"CRYPTO": {"last_spoken": 0}, "NASDAQ": {"last_spoken": 0}, "BIST": {"last_spoken": 0}}

def speak_turkish(text):
    # Türkçe sesli bildirimler kapatıldı (kullanıcı kararı 2026-10-16); başarı/zarar bip melodileri (live_stream _play_alarm) sürer.
    return
    import platform
    if platform.system() != "Windows":
        return
    import requests, urllib.parse, subprocess, time, os
    try:
        url = f'https://translate.google.com/translate_tts?ie=UTF-8&q={urllib.parse.quote(text)}&tl=tr&client=tw-ob'
        res = requests.get(url, timeout=5)
        if res.status_code == 200:
            filename = f"voice_alert_{int(time.time())}.mp3"
            with open(filename, 'wb') as f:
                f.write(res.content)
            
            ps_cmd = f'''
            Add-Type -AssemblyName presentationCore
            $mp = New-Object system.windows.media.mediaplayer
            $mp.open('{filename}')
            $mp.Play()
            Start-Sleep -Seconds 10
            $mp.Stop()
            $mp.Close()
            Remove-Item -Path '{filename}' -ErrorAction SilentlyContinue
            '''
            subprocess.Popen(['powershell', '-Command', ps_cmd], creationflags=subprocess.CREATE_NO_WINDOW)
    except:
        pass
# Kisa cache — karar matrix'i dashboard'da stale görünmesin (6 sn optimum stabil akış)
_matrix_cache = {"data": None, "ts": 0}


def _xray_est_fields(sym, market):
    """NASDAQ satırı için Alpaca IEX işlem/kotasyonundan TAHMİNİ taker oranı (services/market_feed/stock_flow.py). Kripto/BIST: boş.
    Ayrı alanlarda taşınır; xray_ratio (karar girdisi) hisse için doldurulmaz."""
    if str(market).upper() != "NASDAQ":
        return {}
    try:
        from services.market_feed.stock_flow import stock_flow
        snap = stock_flow.snapshot(str(sym).upper())
    except Exception:
        snap = None
    if not snap:
        return {"xray_est_ratio": None, "xray_est_reason": "akış verisi yok (seans kapalı ya da abone değil)"}
    return {"xray_est_ratio": snap.get("ratio"), "xray_est_n": snap.get("n_trades"), "xray_est_window_min": snap.get("window_min"),
            "xray_est_age_s": snap.get("age_s"), "xray_est_method": snap.get("method"), "xray_est_reason": snap.get("reason")}
# Gölge arena pozisyon kotaları (TEK KAYNAK: düşünce akışı/panel bu sayıları buradan okur; metne sabit sayı yazılmaz)
from core.config import settings as _shadow_cfg
# Gölge otonom arena TEST modudur: varlık sınırı yüksek (kullanıcı kararı toplam 40; örnek zenginliği = öğrenme). Ayarlardan okunur.
SHADOW_QUOTA = {"CRYPTO": int(_shadow_cfg.shadow_quota_crypto), "NASDAQ": int(_shadow_cfg.shadow_quota_nasdaq), "BIST": int(_shadow_cfg.shadow_quota_bist)}
SHADOW_TOTAL_MAX = int(_shadow_cfg.shadow_total_max)
_ext_sig_cache = {"ts": 0.0, "data": {}}


def _external_signals() -> dict:
    """news_pulse'un yazdığı sembol başına haber/SOSYAL nabız (data/external_signals.json; tanh -1..+1). 60 sn önbellek.
    GÖZLEM: sıralama puanına ETKİSİZ (etkisi tahta etiketleriyle ölçülene kadar); yoksa {}."""
    now = time.time()
    if now - _ext_sig_cache["ts"] < 60.0:
        return _ext_sig_cache["data"]
    data = {}
    try:
        import json as _json
        p = os.path.join(os.getcwd(), "data", "external_signals.json")
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8") as fh:
                data = _json.load(fh) or {}
    except Exception:
        data = {}
    _ext_sig_cache.update(ts=now, data=data)
    return data


_thought_last_state = {}   # düşünce akışı: sembol -> (faz, rütbe, giriş-hazır) — yalnız değişim yazılır
_CACHE_TTL = 6  # saniye (hızlı akış + sıfır CPU yığılması)
_matrix_lock = asyncio.Lock()
_score_history = {}  # { "AAPL": [(timestamp, score), ...], ... }
_last_rankings = {}   # market -> {symbol: rank}

# ── DARWINİSTİK KAPALI DEVRE ÖĞRENME AĞIRLIKLARI (2 SAATLİK EVRİM ÖNBELLEĞİ) ──
_darwin_weights_cache = {"data": {}, "ts": 0}
_DARWIN_WEIGHTS_FILE = "data/darwin_learned_weights.json"
NON_TRADABLE_BENCHMARKS = {
    "VIX", "SPY", "QQQ", "DIA", "IWM", "DXY", "USDOLLAR", "XU100", "BIST100", "BTC.D", "ETH.D", "USDT.D"
}

def _ctx_tag() -> dict:
    """Gölge işleme eklenen piyasa bağlamı (seans/faz/rejim/tehdit/makro): sonradan 'hangi bağlamda ne oldu' için."""
    try:
        from services.engine.market_sniffer import market_sniffer
        return market_sniffer.entry_tag()
    except Exception:
        return {}


def _get_darwin_learned_boost(symbol: str, market_name: str = "") -> float:
    """
    2 saatlik Darwin Arena periyodunda test edilmiş ampirik sonuçlara göre
    varlığa canlı skorlama desteği (+3.5 - +4.0) veya sahte kırılım cezası (-7.0) verir.
    Ayrıca Varlık Grubu x Piyasa Rejimi çıkarımlarını da hesaba katar.
    Dosyayı her 30 saniyede bir yeniden okuyarak CPU dostu önbellekleme yapar.
    """
    global _darwin_weights_cache
    now = time.time()
    if (now - _darwin_weights_cache["ts"]) > 30:
        try:
            import json, os
            if os.path.exists(_DARWIN_WEIGHTS_FILE):
                with open(_DARWIN_WEIGHTS_FILE, "r", encoding="utf-8") as f:
                    _darwin_weights_cache["data"] = json.load(f)
            else:
                _darwin_weights_cache["data"] = {}
        except Exception:
            pass
        _darwin_weights_cache["ts"] = now

    weights = _darwin_weights_cache.get("data", {})
    if not weights:
        return 0.0

    clean_sym = symbol.upper().replace("BINANCE:", "").replace("CRYPTO:", "")
    base_boost = 0.0

    # 1. Kanıtlanmış Kazananlar (Proven Winners) Bonusu
    proven_winners = weights.get("proven_winners", {})
    if clean_sym in proven_winners or symbol.upper() in proven_winners:
        boost_info = proven_winners.get(clean_sym) or proven_winners.get(symbol.upper(), {})
        expires_at = boost_info.get("expires_at", 0)
        if expires_at == 0 or now < expires_at:
            base_boost += float(boost_info.get("score_bonus", 3.5))

    # 2. Sahte Kırılım / Zarar Cezası (Penalized / Toxic Breakouts)
    penalized = weights.get("penalized_symbols", {})
    if clean_sym in penalized or symbol.upper() in penalized:
        pen_info = penalized.get(clean_sym) or penalized.get(symbol.upper(), {})
        expires_at = pen_info.get("expires_at", 0)
        if expires_at == 0 or now < expires_at:
            base_boost += float(pen_info.get("score_penalty", -7.0))

    # 3. Varlık Grubu x Rejim Uyumluluk Çıkarımı
    regime_adaptations = weights.get("regime_group_adaptations", {})
    if market_name and market_name in regime_adaptations:
        m_adapt = regime_adaptations.get(market_name, {})
        if _adaptation_fresh(m_adapt, now):
            base_boost += float(m_adapt.get("group_score_boost", 0.0))

    return base_boost


ADAPT_MAX_AGE_S = 6 * 3600


def _adaptation_fresh(m_adapt: dict, now: float) -> bool:
    """Grup x rejim ayarı yalnız TAZEYSE uygulanır. Bu alanın kodda yazıcısı yok (arena eski değeri kopyalar): VPS'teki 14 Ekim
    değeri (NASDAQ/BIST -2.0, 'WinRate %0.0', rejim STABLE_TREND) 3 gün boyunca çöküş rejiminde bile her skora uygulanıyordu.
    updated_at okunamazsa ya da eskiyse yok sayılır (sessiz kalıcı ceza yok)."""
    try:
        import calendar
        ts = calendar.timegm(time.strptime(str(m_adapt.get("updated_at", ""))[:16], "%Y-%m-%d %H:%M"))
        return 0 <= now - ts <= ADAPT_MAX_AGE_S
    except Exception:
        return False


def _hysteresis_sort(items, market_name: str):
    """
    +2 İstikrar ve Görsel Çapa Motoru (Visual Stability & Hysteresis Lock):
    1. Önceki tick'te ilk 3'te olan bir varlık, arkasından gelen rakip aday en az +3.0 puan
       net fark atmadıkça yerini kaybetmez (Micro-jitter ve sürekli takla atma engellenir).
    2. Ancak varlık kırmızı muma dönerse veya zirveden %1.8+ düşüş yerse, çapa ANINDA kalkar
       ve varlık anında listeden aşağı yuvarlanır (Sıfır Gecikme).
    """
    prev_ranks = _last_rankings.get(market_name, {})
    
    from services.engine.fair_rank import sort_key as _fair_sort_key

    def sort_key(item):
        # [ADİL YARIŞ R5] (tier, KIRPILMAMIŞ rank_key + histerezis): 95 tavanında eşitlik olmaz.
        # FLASH ÖNCELİĞİ: flash_priority işaretli satırlar önce (kendi aralarında yine tier/skor); ayar kapalıysa bayrak hiç yazılmaz.
        # Veto (olasılık alanı vb.) podium_eligible=False yaptıysa flash önceliği de geçersiz: vetolu satır tepede kalamaz (19 Eki: HBAR/SOXLB/RUNE/SAND vakası)
        # KAPI SONRASI SIRA (5 Ara): rejim kovalama / olasılık alanı kapıları podium_eligible=False yapar ama tier'ı düşürmez; eskiden
        # elenen satır yüksek tier'ıyla uygunların ÖNÜNDE kalıyordu (MEGA_BULL'da geri testte 150 kesitin 35'i). Uygunluk tier'dan önce gelir;
        # bayrağı hiç olmayan satır (eski davranış) uygun sayılır.
        _elig = item.get("podium_eligible") is not False
        return (1 if (item.get("flash_priority") and _elig) else 0, 1 if _elig else 0) + tuple(_fair_sort_key(item, prev_ranks.get(item.get("symbol", ""), 999)))

    # [R6] Tam eşitlikte sonuç girdi sırasına (dict sırası) bağlı olmasın: sembole göre deterministik ön sıra.
    items = sorted(items, key=lambda _i: str(_i.get("symbol", "")))
    sorted_items = sorted(items, key=sort_key, reverse=True)
    _last_rankings[market_name] = {it["symbol"]: idx + 1 for idx, it in enumerate(sorted_items)}
    return sorted_items


def _number(value, default: float) -> float:
    try:
        return float(value) if value is not None else default
    except (TypeError, ValueError):
        return default

def _rsi_contribution(rsi: float) -> float:
    """RSI için tek, birleşik puan katkısı — çift sayımı önler.
    [KONSEY DÜZELTMESİ] slice_rsi ile çifte sayımı önlemek için bu fonksiyon
    artık sadece ikincil skorlamada (karar katmanı) kullanılır.
    Güven skoru dilimi (slice_rsi) birincil RSI katkısını taşır.
    """
    if rsi >= 75.0:  return -6.0   # Aşırı alım / zirve riski — ceza (slice_rsi zaten 0)
    elif rsi >= 68.0: return -1.0  # Trendin sonları / hafif ceza
    elif rsi >= 60.0: return +0.5  # Güçlü trend — küçük destek bonus
    elif rsi >= 50.0: return +2.0  # Erken kırılım — orta bonus
    elif rsi >= 40.0: return +3.0  # Dipten dönüş — adil bonus (slice_rsi ile toplamda dengeli)
    elif rsi >= 25.0: return +4.0  # Aşırı satım — dip fırsat bonus
    else:             return -3.0  # Serbest düşüş paniği

@router.get("/live-matrix")
async def get_live_buy_sell_wait_matrix():
    """
    Anlik Gercek Zamanli BUY / SELL / WAIT Canli Sinyal Kokpiti
    5 saniye önbellekle TradingView yükünü azaltır; snapshot yaş kapısı ayrıca uygulanır.
    """
    global _matrix_cache
    
    # Hızlı kontrol (Kilitsiz - Fast Path)
    now = time.time()
    if _matrix_cache["data"] is not None and (now - _matrix_cache["ts"]) < _CACHE_TTL:
        return _matrix_cache["data"]

    # Eğer cache yoksa veya süresi dolmuşsa kilit bekle
    async with _matrix_lock:
        # Kilit açıldığında başka bir request cache'i doldurmuş olabilir (Double-checked locking)
        now = time.time()
        if _matrix_cache["data"] is not None and (now - _matrix_cache["ts"]) < _CACHE_TTL:
            return _matrix_cache["data"]
        
        live_data = await asyncio.to_thread(tradingview_live_client.fetch_live_market_data)

    overview = market_hours_validator.get_market_overview()
    matrix_results = []
    t_sec = int(time.time() * 1.5)
    
    for sym, data in live_data.items():
        # === TOXIC ASSET & MEME COIN & STABLECOIN GUARD ===
        # [ADİL YARIŞ R5] Alt-string eşleşmesi meşru varlıkları eliyordu (BBBUSDT~BUSD, CAT hissesi~CAT);
        # taban varlık adı üzerinden, yalnız kripto için ve kısa anahtarlarda birebir eşleşme.
        from services.engine.fair_rank import is_toxic_crypto_symbol as _is_toxic
        if _is_toxic(sym, str(data.get("market") or "")):
            continue
            
        base_price = float(data.get("price", 0.0))
        if base_price <= 0:
            continue
        # [R6] -1.0 "yükleniyor/ban" sentinel'i satış baskısı sanılmasın (ölümcül tuzak yanlış alarmı)
        from services.engine.fair_rank import sanitize_xray as _sx
        data = dict(data)
        data["xray_ratio"] = _sx(data.get("xray_ratio"))
        quality_fields = ("rsi", "macd", "volume_ratio", "atr_pct", "adx", "cmf")
        missing_fields = list(data.get("missing_fields") or [])
        available_quality_fields = [field for field in quality_fields if field not in missing_fields and data.get(field) is not None]
        indicator_coverage = round(len(available_quality_fields) / len(quality_fields), 2)
        source_ts = float(data.get("source_timestamp") or data.get("last_updated_ts") or 0.0)
        data_age_seconds = round(max(0.0, time.time() - source_ts), 1) if source_ts > 0 else None
        stale_snapshot = data_age_seconds is None or data_age_seconds > 180.0
        critical_missing = [field for field in ("rsi", "macd", "volume_ratio", "adx", "cmf") if field in missing_fields or data.get(field) is None]
        if "atr" in missing_fields or data.get("atr_pct") is None:
            critical_missing.append("atr")
        data_gate_blocked = stale_snapshot or bool(critical_missing)
        data_quality = "STALE" if stale_snapshot else ("INSUFFICIENT" if critical_missing else "FULL")
        decision_gate = "DATA_BLOCKED" if data_gate_blocked else "ALLOW_ENTRY"
        rsi = _number(data.get("rsi"), 50.0)
        macd = _number(data.get("macd"), 0.0)
        vol_ratio = _number(data.get("volume_ratio"), 0.0)
        chg = _number(data.get("change_pct"), 0.0)
        
        # Piyasa türünü ve durumunu belirle
        market = data.get("market") or market_hours_validator.get_market_type(sym)
        if market not in ["CRYPTO", "BIST", "NASDAQ"]:
            market = market_hours_validator.get_market_type(sym)
            
        market_status = overview.get(market, {"is_open": False, "status_badge": "🔴 KAPALI", "session_text": ""})
        is_open = market_status.get("is_open", False)
        # Seans kapalıyken canlı hacim oranı ÖLÇÜLEMEZ (istemci artık uydurma 1.0 yerine None gönderir): bu, 'eksik veri'
        # engeli değil 'SEANS_DIŞI' durumudur; kutuda hacim oranı '-' görünür.
        if not is_open and "volume_ratio" in critical_missing:
            critical_missing = [f for f in critical_missing if f != "volume_ratio"]
            data_gate_blocked = stale_snapshot or bool(critical_missing)
            data_quality = "STALE" if stale_snapshot else ("INSUFFICIENT" if critical_missing else "FULL")
            decision_gate = "DATA_BLOCKED" if data_gate_blocked else "ALLOW_ENTRY"
        
        # Gerçek fiyatı kullan (yapay dalgalanma kaldırıldı)
        price = base_price
        
        # OTONOM GÖLGE ARENA DİNAMİK FİYAT & PNL GÜNCELLEMESİ (Canlı İz Sürme)
        shadow_p = next((p for k, p in live_trade_manager.shadow_positions.items() if (k == sym or p.symbol.upper() == sym.upper()) and "CLOSED" not in p.status), None)
        if shadow_p and price > 0:
            shadow_p.current_price = price
            shadow_p.unrealized_pnl = (price - shadow_p.entry_price) * shadow_p.quantity
            shadow_p.unrealized_pnl_pct = ((price - shadow_p.entry_price) / shadow_p.entry_price) * 100
            
            # Canlı TP/SL & Zaman Stopu (Maksimum 6 Saat / 360 Dk) Kontrolü
            from datetime import datetime, timezone
            try:
                if getattr(shadow_p, 'opened_at', None):
                    if 'UTC' in shadow_p.opened_at:
                        opened_dt = datetime.strptime(shadow_p.opened_at.replace(' UTC', ''), "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
                    else:
                        opened_dt = datetime.fromisoformat(shadow_p.opened_at)
                    duration_mins = int((datetime.now(timezone.utc) - opened_dt).total_seconds() / 60)
                else:
                    duration_mins = 0
            except Exception:
                duration_mins = 0

            # [R10] GERÇEK MFE/MAE: arşivdeki 'unrealized_peak_pct' aslında SON getiriydi (tepe kaydı yoktu).
            shadow_p.highest_price_seen = max(float(getattr(shadow_p, "highest_price_seen", 0.0) or 0.0), price)
            _lo = float(getattr(shadow_p, "lowest_price_seen", 0.0) or 0.0)
            shadow_p.lowest_price_seen = price if _lo <= 0 else min(_lo, price)

            # KAZANANI KOŞTUR, KAYBEDENİ KES (getiri/risk 0.58 idi: kazançlar 60 dk'da kırpılıyor, kayıplar stop'a kadar koşuyordu).
            # Maliyeti (gidiş-dönüş) 1.5 katı aşan kâr: stop başa-baş+maliyete çekilir ve süre 150 dk'ya uzar (giriş mesajındaki
            # max_holding_minutes=150 ile tutarlı). Diğerleri 60 dk'da rotasyona girer. Aşırı alım-satım maliyeti azalır.
            try:
                from services.engine import loss_guard as _lg2
                _cost = _lg2.round_trip_cost_pct(shadow_p.market)
            except Exception:
                _cost = 0.4
            # CANLIYLA HİZALI (17 Eki denetimi): kilit eskiden +%0.6'da tam maliyet seviyesine (+%0.40 = net 0 tavanı) konuyor, 40 sn
            # gecikme + kaba fiyat tikiyle 146 kilidin net ortalaması -%0.15 çıkıyordu; 60 dk rotasyon ise işlemleri maliyeti çıkaramadan
            # kesiyordu (kripto arena kaybının ~%80'i maliyet). Canlı: başa-baş yalnız tepe >= be_floor (kripto >= %2), tutuş 180 dk.
            _peak = (shadow_p.highest_price_seen / shadow_p.entry_price - 1.0) * 100.0 if shadow_p.entry_price > 0 else 0.0
            try:
                from services.risk_engine.dynamic_exit import be_floor as _bef
                _floor = float(_bef(shadow_p.symbol, shadow_p.market, shadow_p.entry_price))
            except Exception:
                _floor = max(3.0 * _cost, 1.2)
            _in_profit = _peak >= max(_floor, 3.0 * _cost)
            if _in_profit:
                _be = round(shadow_p.entry_price * (1 + (_cost + 0.15) / 100.0), 8)
                if _be > shadow_p.stop_loss_price and price * 0.998 >= _be:
                    shadow_p.stop_loss_price = _be
                    shadow_p.break_even_activated = True
            hold_limit = 240 if (_in_profit or getattr(shadow_p, "break_even_activated", False)) else 180
            is_timeout = (duration_mins >= hold_limit)
            is_tp = price >= shadow_p.target_profit_price
            is_sl = price <= shadow_p.stop_loss_price
            
            if is_tp or is_sl or is_timeout:
                from services.engine.experience_memory_engine import experience_memory_engine, TradePostMortem
                # Kazanç artık MALİYET düşülmüş getiriye göre (eskiden çıkış>=giriş: 0 getiri bile "kazanç" sayılıyordu)
                is_win = (shadow_p.unrealized_pnl_pct - _cost) > 0.0
                if is_timeout and not is_tp and not is_sl:
                    exit_reason = f"Zaman Stopu & Podyum Rotasyonu ({duration_mins} dk)"
                    lesson = f"Gölge Arena: yarış süresi doldu. Pozisyon kapatıldı, podyumdaki yeni aday yarışa alınıyor ({'Kâr: %' if is_win else 'Zarar: %'}{shadow_p.unrealized_pnl_pct:.2f})."
                elif is_tp:
                    exit_reason = "Otonom TP (Kâr Alındı)"
                    lesson = f"Gölge Arena: Hedef kâr seviyesine ulaşıldı (+%{shadow_p.unrealized_pnl_pct:.2f})."
                elif shadow_p.stop_loss_price >= shadow_p.entry_price:
                    # Stop girişin ÜSTÜNDE (kâr kilidi: başa-baş+maliyet): bu bir 'zarar kes' değil, kâr korumasıdır
                    exit_reason = "Kâr Kilidi (başa-baş+maliyet stop)"
                    lesson = f"Gölge Arena: kâr kilidi stopu tetiklendi (%{shadow_p.unrealized_pnl_pct:.2f})."
                else:
                    exit_reason = "Zarar Kes (Stop Loss)"
                    lesson = f"Gölge Arena: Stop seviyesi tetiklendi (%{shadow_p.unrealized_pnl_pct:.2f})."

                sim_trade = TradePostMortem(
                    trade_id=shadow_p.id,
                    symbol=shadow_p.symbol,
                    action="BUY",
                    entry_price=shadow_p.entry_price,
                    exit_price=price,
                    pnl_amount=shadow_p.unrealized_pnl,
                    pnl_pct=shadow_p.unrealized_pnl_pct,
                    is_win=is_win,
                    market_regime=shadow_p.entry_indicators.get("market_regime", "DİNAMİK YARIŞ SÜZGECİ"),
                    indicators_at_entry={"score": shadow_p.confidence_score},
                    lesson_learned=lesson,
                    timestamp=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                    duration_minutes=duration_mins,
                    exit_reason=exit_reason,
                    algorithmic_action_plan="6 Saat Zaman Stopu ve Liyakat Süzgeci disipliniyle infaz edildi."
                )
                experience_memory_engine.trade_history.append(sim_trade)
                experience_memory_engine.save_memory()
                shadow_p.status = "CLOSED_TEST"
                
                # Kalıcı arşive ve Darwin evrim motoruna mühürle
                try:
                    from services.engine.shadow_archive_engine import shadow_archive_engine
                    from services.engine.darwin_evolution_engine import darwin_evolution_engine
                    
                    shadow_archive_engine.record_shadow_closed(
                        pos=shadow_p,
                        exit_price=price,
                        exit_reason=exit_reason,
                        is_success=is_win,
                        duration_mins=duration_mins
                    )
                    
                    darwin_evolution_engine.record_trade_experience({
                        "trade_id": shadow_p.id,
                        "symbol": shadow_p.symbol,
                        "market": shadow_p.market,
                        "side": shadow_p.side,
                        "entry_price": shadow_p.entry_price,
                        "exit_price": price,
                        "pnl_amount": shadow_p.unrealized_pnl,
                        "pnl_pct": shadow_p.unrealized_pnl_pct,
                        "is_win": is_win,
                        "exit_reason": exit_reason,
                        "duration_minutes": duration_mins,
                        "market_regime": shadow_p.entry_indicators.get("market_regime", "DİNAMİK YARIŞ SÜZGECİ"),
                        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                    })
                except Exception as ex_arch:
                    logger.error(f"[SHADOW CLOSE HOOK] Arşiv ve Darwin kaydetme hatası: {ex_arch}")

                # Kapanan varlığa 120 dakika dinlenme karantinası koy (Sürekli alıp satma döngüsünü engelle)
                clean_sym_key = sym.upper().replace("BINANCE:", "").replace("CRYPTO:", "")
                if hasattr(live_trade_manager, "shadow_cooldown"):
                    live_trade_manager.shadow_cooldown[clean_sym_key] = time.time() + 7200

                # Kapalı pozisyonu bellekten sil ve slotu aç
                keys_to_del = [k for k, p in live_trade_manager.shadow_positions.items() if p.id == shadow_p.id or k == sym]
                for k in keys_to_del:
                    live_trade_manager.shadow_positions.pop(k, None)

                # Kalan aktif pozisyonları diske atomik yedekle
                try:
                    from services.engine.shadow_archive_engine import shadow_archive_engine
                    shadow_archive_engine.save_active_positions(live_trade_manager.shadow_positions)
                except Exception:
                    pass

                try:
                    from services.engine.bot_thought_stream import bot_thought_stream
                    bot_thought_stream.add_throttled(
                        category="⚔️ GÖLGE KAPANDI", 
                        symbol=sym, 
                        message=f"{sym} {exit_reason} ile kapandı! PnL: %{shadow_p.unrealized_pnl_pct:.2f} (Süre: {duration_mins} dk)", 
                        level="WARN" if not is_win else "SUCCESS", 
                        cooldown_sec=10
                    )
                except Exception:
                    pass

        # RSI Geçmişi Takibi
        if sym not in rsi_history:
            rsi_history[sym] = []
        rsi_history[sym].append(rsi)
        if len(rsi_history[sym]) > 10:
            rsi_history[sym].pop(0)
            
        hist = rsi_history[sym]
        rsi_climbed_from_40 = False
        if len(hist) >= 3 and rsi > 55.0:
            # Varlık 40'dan 55'e düzenli/kademeli çıktı mı?
            min_recent_rsi = min(hist)
            if 40.0 <= min_recent_rsi <= 50.0 and hist[-1] > hist[-2]:
                rsi_climbed_from_40 = True

        # OTONOM ML & YÜKSELİŞ POTANSİYELİ PUANLAMASI (Standart Yarış Modu)
        score = 0
        
        stoch_k_value = _number(data.get("stoch_k"), 50.0)
        adx_value = _number(data.get("adx"), 25.0)
        cmf_value = _number(data.get("cmf"), 0.0)
        atr_pct_value = _number(data.get("atr_pct"), 1.5)
        supertrend_bullish_value = bool(data.get("supertrend_bullish", False))
        
        candle_high = _number(data.get("candle_high"), price)
        candle_low = _number(data.get("candle_low"), price)
        candle_open = _number(data.get("candle_open"), price)
        
        # 1. RSI Katkısı — BİRLEŞİK FONKSİYON (eski çift sayım kaldırıldı)
        score += _rsi_contribution(rsi)
        
        # 2. Diğer Temel İndikatörler
        if macd >= 0.0: score += 1
        if data.get("ema_golden_cross", False): score += 2  # Güçlü sinyal
        if data.get("vwap_bullish", False): score += 1
        
        if vol_ratio >= 1.5: score += 3  # Hacim patlaması (Balina)
        elif vol_ratio >= 0.80: score += 1
        
        if 20.0 <= stoch_k_value <= 80.0: score += 1
        if adx_value >= 20.0: score += 1  # Trend yeni başlıyor/güçleniyor
        
        # ── XR (X-RAY) & CMF ÇAPRAZ DOĞRULAMASI (BALİNA TUZAKLARI) ──
        # Taker Satış/Alış ile Kurumsal Para Akışı uyumsuzlukları
        xray_val = data.get("xray_ratio")
        if xray_val is not None and xray_val != -1.0:
            if xray_val <= 0.8:
                if cmf_value > 0.05 and chg > 0:
                    score += 6 # EMİLİM olabilir: taker satış baskın ama fiyat yükseliyor ve CMF pozitif (kesin değil)
                else:
                    score -= 3 # Gerçek Satış Kanamsı
            elif xray_val >= 1.5:
                if cmf_value < -0.05 and chg < 0:
                    score -= 5 # AYRIŞMA: taker alım baskın ama fiyat düşüyor ve CMF negatif (pasif satış duvarı olabilir)
                else:
                    score += 3 # Organik Güçlü Alış
            elif xray_val >= 1.0:
                score += 1 # Pozitif

        # CMF (İç Para Akışı) Saf Değer Katkısı
        if cmf_value > 0.10: score += 2   # Yüksek Kurumsal Para Girişi
        elif cmf_value < -0.10: score -= 2  # Kurumsal çıkış — ceza
        
        if chg >= 0.5 and vol_ratio >= 1.2: score += 2  # Momentum Impulse
        
        # 2.5 Nyao Scalper - Wick Rejection Penalty (Üst Fitil Reddi)
        candle_range = candle_high - candle_low
        if candle_range > (price * 0.001): # Çok küçük dalgalanmaları yoksay (en az binde 1)
            upper_wick = candle_high - price
            upper_wick_ratio = upper_wick / candle_range
            # Eğer üst fitil mumun yarısından (%50) büyükse, sert satış baskısı var demektir
            if upper_wick_ratio > 0.5:
                penalty = 4.0 * upper_wick_ratio  # 0.5 ile 1.0 arası oran -> 2.0 ile 4.0 arası puan cezası
                score -= penalty
        
        # 3. Momentum Fazı — Hacim + RSI + CHG kombinasyonu (Geç Kalmama Kalkanı)
        is_candle_green = (price >= candle_open) if candle_open > 0 else (chg >= 0)
        momentum_phase = "NEUTRAL"
        
        if chg < 0.0 or not is_candle_green:
            # ── DÜŞÜŞ / KANAMA KORİDORU (ASLA POZİTİF ETİKET VERİLEMEZ!) ──
            if chg <= -3.0 or (vol_ratio >= 1.5 and chg < -1.0):
                score -= 8
                momentum_phase = "PANIC_DUMP"
            elif chg < -1.0:
                score -= 5
                momentum_phase = "BLEEDING"
            else:
                score -= 2
                momentum_phase = "PULLBACK"
        else:
            # ── YÜKSELİŞ / YEŞİL KORİDOR ──
            # Eğer varlık halihazırda %3.5'ten fazla uçmuşsa, tepeden alma riskimiz (iğne yeme) çok yüksektir!
            if chg >= 3.5:
                score -= 6
                momentum_phase = "LATE_ENTRY_RISK"
            elif vol_ratio >= 2.0 and is_candle_green and chg >= 0.5:
                score += 5
                momentum_phase = "WHALE_WAVE"
            elif 40.0 <= rsi <= 65.0 and data.get("ema_golden_cross", False) and is_candle_green and chg >= 0.2:
                score += 4
                momentum_phase = "FRESH_BREAKOUT"
            elif rsi < 42.0 and vol_ratio >= 1.3 and is_candle_green and chg >= 0.1:
                # Gerçek erken dip patlaması: Yalnızca yeşil mum ve pozitif ivme varsa!
                score += 3
                momentum_phase = "EARLY_EXPLOSION"
        
        # 2. ML Otonom Hafıza Katkısı (Geçmiş başarıya göre ekstra puan)
        from services.engine.experience_memory_engine import experience_memory_engine
        ml_eval = experience_memory_engine.evaluate_signal_against_memory(sym, "BUY", {"rsi": rsi, "volume_ratio": vol_ratio}, "LIVE_MATRIX")
        if ml_eval["is_safe"]:
            score += int(ml_eval["confidence_modifier"] * 10.0) # +0.20 -> +2 puan
        else:
            score -= 10 # TOXIC ASSET ENGELİ
        
        open_pos = next((p for p in live_trade_manager.positions.values() if p.symbol.upper() == sym.upper() and p.status == "OPEN"), None)
        
        # GERÇEK/PAPER POZİSYON CANLI FİYAT VE PNL GÜNCELLEMESİ (Donma Sorunu Çözümü)
        if open_pos and price > 0:
            open_pos.current_price = price
            open_pos.unrealized_pnl = (price - open_pos.entry_price) * open_pos.quantity
            open_pos.unrealized_pnl_pct = ((price - open_pos.entry_price) / open_pos.entry_price) * 100
            
            # Not: Gerçek piyasa emri Stop-Loss ve TP kontrolleri 'live_stream.py' içindeki
            # kendi ayrı thread'inde (update_market_data) sürekli yapılıyor.
            # Ancak arayüzün (Dashboard) donmaması için fiyatı buradan da modele işliyoruz.
        
        # === KAZAN-KAZAN: RİSK KALKANI ENTEGRASYONU (DASHBOARD SKORU İÇİN) ===
        stoch_k = _number(data.get("stoch_k"), 50.0)
        cmf = _number(data.get("cmf"), 0.0)
        atr_pct = _number(data.get("atr_pct"), 1.5)
        adx = _number(data.get("adx"), 25.0)
        ema_golden = data.get("ema_golden_cross", False)
        supertrend_bullish = bool(data.get("supertrend_bullish", False))
        
        fakeout_res = fakeout_guard.check(
            symbol=sym, price=price, change_pct=chg, vol_ratio=vol_ratio,
            rsi=rsi, cmf=cmf, stoch_k=stoch_k, atr_pct=atr_pct
        )
        
        # Sıkışma / Yay Gerilme Ön-Tespiti (Henüz yükselmemiş dip cevherlerini koru)
        is_spring_setup = (
            (-0.3 <= chg <= 2.2)
            and (cmf >= 0.0 or (data.get("xray_ratio") or 1.0) >= 1.05)
            and (42.0 <= rsi <= 64.0)
            and is_candle_green
        )

        risk_block_reason = None
        if vol_ratio < 0.35:
            score -= 10
            if momentum_phase not in ("PANIC_DUMP", "BLEEDING"):
                momentum_phase = "DEAD_VOLUME"
            risk_block_reason = f"💀 Ölü Tahta (Hacim Yok: {vol_ratio}x)"
        elif fakeout_res.is_fakeout and fakeout_res.confidence >= 0.90:
            score -= 8
            if momentum_phase not in ("PANIC_DUMP", "BLEEDING"):
                momentum_phase = "FAKEOUT_RISK"
            short_reason = fakeout_res.reason.split(":")[-1].strip() if ":" in fakeout_res.reason else fakeout_res.reason
            risk_block_reason = f"🚨 Sahte Kırılım ({short_reason})"
        elif fakeout_res.is_fakeout:
            score -= 3  # Soft fakeout: Hard block yok, sadece puan indirimi
        elif vol_ratio < 0.85 and not is_spring_setup:
            # Yay gerilmiş cevherlerde ve seans başlarında sakin hacim akümülasyondur, hard block kaldırıldı!
            score -= 1.5
            if momentum_phase not in ("PANIC_DUMP", "BLEEDING"):
                momentum_phase = "LOW_VOLUME_ACCUMULATION"
        elif adx < 20.0 and chg > 0.5 and not ema_golden and vol_ratio < 1.2 and not is_spring_setup:
            score -= 2
            if momentum_phase not in ("PANIC_DUMP", "BLEEDING"):
                momentum_phase = "WEAK_TREND"
        elif ema_golden and not supertrend_bullish and not is_spring_setup:
            score -= 3
            if momentum_phase not in ("PANIC_DUMP", "BLEEDING"):
                momentum_phase = "MIXED_TREND"
            
        # === YALITILMIŞ BÜÜE VE KAPASITE DİSİPLİNİ ===
        # Kripto (Binance) ve Hisse Senedi (Alpaca) birbirinden ÜzelÜ tutulur.
        # Kripto: maks 10 pozisyon, Hisse: maks 12 pozisyon.
        is_crypto_sym = ("USDT" in sym.upper() or sym.upper().endswith("BTC") or "/" in sym)
        if is_crypto_sym:
            crypto_open = [p for p in live_trade_manager.positions.values() if p.status == "OPEN" and p.market == "CRYPTO"]
            crypto_invested = sum(p.nominal_value for p in crypto_open)
            market_limit = 6
            market_open_count = len(crypto_open)
            budget_used = crypto_invested
            budget_limit = 1200.0  # Binance tarafı
        else:
            stock_open = [p for p in live_trade_manager.positions.values() if p.status == "OPEN" and p.market != "CRYPTO"]
            stock_invested = sum(p.nominal_value for p in stock_open)
            market_limit = 12
            market_open_count = len(stock_open)
            budget_used = stock_invested
            budget_limit = 8000.0  # Alpaca tarafı
        
        if not open_pos and not risk_block_reason:
            if market_open_count >= market_limit:
                risk_block_reason = f"Bütçe Dolu ({market_open_count}/{market_limit} pozisyon). Nadir fırsatlar için rotasyon modu bekleniyor."
            elif budget_limit > 0 and budget_used >= (budget_limit * 0.92):
                # Bütüenin %92'si dolysa sadece çok güçlü fırsatlar girebilir
                if score < 6:
                    risk_block_reason = f"Bütçe Esneme Bölgesinde (${budget_used:.0f}/${budget_limit:.0f}). Güçlü fırsatlar için saklanıyor (Skor: {score})."
            
        active_positions_list = [
            p for p in live_trade_manager.positions.values() 
            if p.status == "OPEN" and p.market == market
        ]
        try:
            from services.risk_engine.rotation_engine import rotation_engine
        except ImportError:
            rotation_engine = None

        rotation_check = {"rotate": False}
        if not open_pos and not risk_block_reason and not data_gate_blocked:
            try:
                if rotation_engine:
                    rotation_check = rotation_engine.evaluate_rotation(sym, score, data, active_positions_list)
            except Exception:
                pass

        if not is_open:
            decision = "WAIT"
            badge = "🔴 PİYASA KAPALI"
            reason = "Seans saatleri dışında olduğu için işlem yapılamaz."
        elif open_pos:
            decision = "HOLD"
            badge = "🟢 POSITION_OPEN"
            reason = f"Açık Pozisyon Aktif (Giriş: ${open_pos.entry_price}, PnL: ${open_pos.unrealized_pnl})"
        elif rotation_check.get("rotate", False):
            decision = "ROTATE"
            badge = "🔄 ROTASYON ONAYI"
            reason = rotation_check.get("reason", "Nadir ve güçlü kâr fırsatı yakalandı, rotasyon öneriliyor.")
            score += 15 # Rotasyon sinyalini en üste taşımak için devasa puan
        elif risk_block_reason:
            decision = "WAIT"
            badge = "🚧 RISK_BLOCK"
            reason = risk_block_reason
            
            # GÖLGE İŞLEM ENJEKSİYONU (Manuel Trade İçin) - SADECE PİYASA AÇIKSA!
            if is_open and score >= 5 and vol_ratio >= 1.5:
                try:
                    from services.engine.bot_thought_stream import bot_thought_stream
                    sl_level = price * (1 - (atr_pct / 100))
                    tp_level = price * (1 + (atr_pct * 2 / 100))
                    msg = f"GÖLGE İŞLEM (Manuel Fırsat): {sym} tetiklendi. Skor: {score}, Hacim: {vol_ratio:.2f}x. Engel Nedeni: {risk_block_reason}. Manuel giriş Pivot: ${price:.6f} | Hedef: ${tp_level:.6f} | Stop: ${sl_level:.6f}"
                    bot_thought_stream.add_throttled(
                        category="⚡ GÖLGE İŞLEM", 
                        symbol=sym, 
                        message=msg, 
                        level="WARN", 
                        cooldown_sec=120
                    )
                    # Sınır Tanımayan Gölge İşlem Ataması (Gölge Arena için)
                    live_trade_manager.open_shadow_position(
                        symbol=sym,
                        side="BUY",
                        tp_pct=atr_pct * 2,
                        sl_pct=atr_pct,
                        entry_price_override=price,
                        reason=risk_block_reason
                    )
                except Exception:
                    pass
        elif data_gate_blocked:
            decision = "WAIT"
            badge = "⏳ DATA_BLOCKED"
            missing_text = ", ".join(critical_missing) if critical_missing else "snapshot_timestamp"
            age_text = f"{data_age_seconds:.1f}s" if data_age_seconds is not None else "bilinmiyor"
            reason = f"⚠️ Eksik Veri Bekletildi (Yaş: {age_text})"
        elif not is_open:
            decision = "WAIT"
            badge = "💤 SEANS_DISI"
            reason = f"Piyasa Kapalı: {market_status.get('session_text', 'Seans saatleri dışında')}"
        elif rsi > 85.0 or macd < -1.5:
            decision = "SELL"
            badge = "🔴 SELL_SIGNAL"
            if rsi > 85.0:
                reason = f"🔥 Aşırı Şişkinlik (RSI={rsi:.1f})"
            else:
                reason = "📉 Negatif MACD (Satıcı Baskısı)"
        elif score >= 5 and vol_ratio >= 1.8:
            decision = "BUY"
            badge = "🟢 EXPLOSIVE_BREAKOUT"
            reason = f"Hacim Patlaması (Vol: {vol_ratio:.1f}x) ve Yüksek Skor ({score})"
            
            # Detaylı Neden Ekleme
            if data.get("vwap_bullish", False):
                reason += " | VWAP Üstü Kurumsal Destek"
            elif data.get("ema_golden_cross", False):
                reason += " | EMA Golden Cross (20>50>200)"
                
        elif (42.0 <= rsi <= 68.0) and vol_ratio >= 1.2 and score >= 3:
            decision = "BUY"
            badge = "🟢 MOMENTUM_BUY"
            reason = f"Hacimli RSI İvmesi (RSI: {rsi:.1f}, Vol: {vol_ratio:.1f}x, Skor: {score})"

        elif is_spring_setup and score >= 2:
            # 💎 KULLANICI KURALI: Henüz gitmemiş, değeri altında, patlamaya hazır dip cevheri!
            decision = "BUY"
            badge = "💎 YAY GERİLDİ"
            reason = f"💎 SIKIŞMA DİP CEVHERİ: CMF {cmf:.2f} Para Girişi | RSI {rsi:.1f} | Henüz Gitmedi (%{chg:+.1f}) | Patlamaya Hazır!"

        elif ema_golden and cmf > 0.02 and is_candle_green and 0.0 <= chg <= 2.2 and score >= 2:
            decision = "BUY"
            badge = "🌟 AKÜMÜLASYON"
            reason = f"🌟 GÜVENLİ GİRİŞ: EMA Golden Cross + CMF {cmf:.2f} Para Girişi | Erken Bölge (%{chg:+.1f})"

        elif score >= 3 and is_candle_green and 0.2 <= chg <= 3.0 and vol_ratio >= 1.0:
            decision = "BUY"
            badge = "🟢 POZİTİF_AKIM"
            reason = f"Sağlıklı Fırsat Akışı (Skor: {score}, Vol: {vol_ratio:.1f}x, İvme: %{chg:+.1f})"
        else:
            decision = "WAIT"
            badge = "🟡 WAIT_PATIENT"
            if 40 <= rsi <= 60:
                reason = "⏳ Yatay Konsolidasyon (Kırılım Bekleniyor)"
            else:
                reason = "⚠️ Uyumsuz İndikatör (Teyit Bekleniyor)"
            
        high = round(float(data["high"]), 4 if price < 1.0 else 2) if data.get("high") else None
        low = round(float(data["low"]), 4 if price < 1.0 else 2) if data.get("low") else None
            
        matrix_results.append({
            "symbol": sym,
            "market": market,
            "is_market_open": is_open,
            "market_status_badge": market_status.get("status_badge", "🔴 KAPALI"),
            "market_session_text": market_status.get("session_text", ""),
            "price": price,
            "change_pct": chg,
            "high": high,
            "low": low,
            "candle_open": candle_open,
            "candle_high": candle_high,
            "candle_low": candle_low,
            "is_green_candle": (price >= candle_open) if candle_open > 0 else (chg >= 0),
            "peak_drawdown_pct": ((candle_high - price) / candle_high * 100.0) if candle_high > 0 else 0.0,
            "bb_width": float(data.get("bb_width") or 0.0),
            # [R6] SAHTE VERİ YOK: eksik alan varsayılanla (RSI 50, ADX 25, ATR 1.5...) kutucuğa SIZMAZ -> None ('-'/'—')
            "rsi": rsi if data.get("rsi") is not None else None,
            "volume_ratio": vol_ratio if data.get("volume_ratio") is not None else None,
            "xray_ratio": data.get("xray_ratio"),
            "xray_age_s": data.get("xray_age_s"),
            "xray_window_min": data.get("xray_window_min"),
            "xray_imbalance": data.get("xray_imbalance"),
            "xray_source": data.get("xray_source"),
            **_xray_est_fields(sym, market),   # NASDAQ tahmini taker oranı (XR~): yalnız gösterim, karar kurallarına girmez
            "mtf_raw": data.get("mtf"),
            "data_delay_s": data.get("data_delay_s", 0),
            "adx": adx_value if data.get("adx") is not None else None,
            "cmf": cmf_value if data.get("cmf") is not None else None,                    # ← Kurumsal para akışı
            "atr_pct": atr_pct_value if data.get("atr_pct") is not None else None,             # ← Dinamik TP için ATR
            "vol_d": data.get("vol_d"),                                                         # ← günlük oynaklık % (dinamik bant birimi)
            "stoch_k": stoch_k_value,             # ← YENİ: Stochastic K
            "supertrend_bullish": supertrend_bullish_value,  # ← YENİ: Trend onayı
            "indicator_coverage": indicator_coverage,
            "data_quality": data_quality,
            "data_age_seconds": data_age_seconds,
            "missing_fields": critical_missing,
            "decision_gate": decision_gate,
            "score": score,
            "momentum_phase": momentum_phase,
            "decision": decision,
            "badge": badge,
            "reason": reason,
            "last_update": data.get("last_update", time.strftime("%H:%M:%S"))
        })
        
    # AI Güven Skoru Entegrasyonu
    from services.engine.experience_memory_engine import experience_memory_engine
    confidence_data = experience_memory_engine.get_asset_confidence_index()
    confidence_map = {item["symbol"].upper(): item for item in confidence_data}
    
    # [R12] ÇOK ZAMAN DİLİMLİ KANIT: göstergeler kendi zaman diliminde (ortalama YOK), piyasa grubu kesitinde yüzdelik; katman payları
    # mikro %40 / ara %35 / makro %25; katman içi ağırlık canlı ölçümle (feature_lab) uyarlanır. Kesit <10 varlıksa eski mutlak-bant mantığı.
    try:
        from services.engine import mtf_evidence as _mtf
        from services.engine.feature_lab import feature_lab as _flab
        _ev_rows = {r_["symbol"].upper(): dict(r_, mtf=r_.get("mtf_raw")) for r_ in matrix_results
                    if r_.get("decision_gate") != "DATA_BLOCKED" and r_.get("is_market_open") and not r_.get("is_reversal")}
        mtf_ev = _mtf.cross_section(_ev_rows, weights_fn=_flab.weights)
        try:
            _flab.record(_ev_rows)
        except Exception as _fe:
            logger.debug(f"[FEATURE LAB] kayıt atlandı: {_fe}")
    except Exception as _me:
        logger.warning(f"[MTF] kanıt hesaplanamadı, eski mantık: {_me}")
        _mtf, mtf_ev = None, {}

    # [F8-F11] ERKEN SİNYAL KANITLARI (early_signal.py): piyasa yönü (tape), sıkışma yaşı (kendi geçmişi / akran kesiti), katalizör,
    # rölatif güç, girişe uygun çıkış planı. Ölçülemeyen kanıt cezalandırılmaz; ölçülmüş ve olumsuz kanıt kapıyı kapatır.
    try:
        from services.engine import early_signal as _es
        _bb_by_mkt: dict = {}
        for r_ in matrix_results:
            if r_.get("is_market_open") and not r_.get("is_reversal") and r_.get("decision_gate") != "DATA_BLOCKED":
                _bbv = float(r_.get("bb_width") or 0.0)
                if _bbv > 0:
                    _bb_by_mkt.setdefault(r_["market"], []).append(_bbv)
                    _es.squeeze_tracker.record(r_["symbol"], _bbv)
        _es.squeeze_tracker.maybe_save()
        _tape = _es.tape_state([{"symbol": r_["symbol"], "market": r_["market"], "chg_4h": (r_.get("mtf_raw") or {}).get("chg_4h")}
                                for r_ in matrix_results if r_.get("is_market_open") and not r_.get("is_reversal")])
    except Exception as _ee:
        logger.warning(f"[ERKEN SİNYAL] kanıtlar hesaplanamadı, eski mantık: {_ee}")
        _es, _tape, _bb_by_mkt = None, {}, {}

    # DİNAMİK BANT: her piyasanın 'tipik' günlük oynaklığı (ölçülmüş varlıkların medyanı). Az veri -> o piyasada ölçek 1.0.
    # Aylık oynaklık seansa bağlı değildir: piyasa kapalıyken de referans kurulur (açılışta bant hazır olur).
    from services.engine import dynamic_bands as _db
    _vol_refs = _db.group_refs(r_ for r_ in matrix_results
                               if not r_.get("is_reversal") and r_.get("decision_gate") != "DATA_BLOCKED")

    for m in matrix_results:
        sym = m["symbol"].upper()
        ai_data = confidence_map.get(sym, {})
        historical_sample = int(ai_data.get("total_trades", 0) or 0) if ai_data else 0

        # ══════════════════════════════════════════════════════════════════════
        # ADİL YARIŞ: AĞIRLIKLI DİLİM (WEIGHTED SLICE) GÜVEN SKORU MİMARİSİ
        # Her sinyal grubu sabit bir pasta dilimine sahip (toplam = 100 puan).
        # Her grup kendi dilimi içinde 0.0 → 1.0 arası normalize edilmiş performans
        # gösterir. Çift sayım, bonus yığılması ve yapay şişirme tamamen ortadan
        # kalktı. Yalnızca gerçek sinyal gücü sıralamayı belirler.
        #
        # DİLİM AĞIRLIKLARI (toplam = 100):
        #   RSI Momentum      : %20  → Fiyat gücü ve dönüş ivmesi
        #   Hacim/CMF         : %25  → Kurumsal para akışı ve katılım
        #   Teknik İndikatörler: %20 → ADX, Stoch, SuperTrend, pozisyon
        #   Fiyat Değişimi    : %10  → Gün içi erken/geç trend tespiti
        #   ML Geçmişi        : %15  → Deneyim hafızası, geçmiş başarı oranı
        #   Veri Kalitesi     : %10  → İndikatör kapsama ve veri tazeliği
        # ══════════════════════════════════════════════════════════════════════

        price     = m.get("price", 0.0)
        rsi       = float(m.get("rsi") or 50.0)
        vol_ratio = float(m.get("volume_ratio") or 1.0)
        xray_ratio = float(m.get("xray_ratio") or 1.0)
        cmf       = float(m.get("cmf") or 0.0)
        adx       = float(m.get("adx") or 0.0)
        stoch_k   = float(m.get("stoch_k") or 50.0)
        supertrend_b = bool(m.get("supertrend_bullish", False))
        chg_pct   = float(m.get("change_pct") or 0.0)
        ind_cov   = float(m.get("indicator_coverage") or 0.0)
        data_age  = float(m.get("data_age_seconds") or 999.0)
        high      = float(m.get("high") or price * 1.02)
        low       = float(m.get("low") or price * 0.98)
        candle_open  = float(m.get("candle_open") or price)
        candle_high  = float(m.get("candle_high") or high)
        candle_low   = float(m.get("candle_low") or low)
        bb_width     = float(m.get("bb_width") or 0.0)

        is_green_candle = (price >= candle_open) if candle_open > 0 else True
        peak_drawdown_pct = ((candle_high - price) / candle_high * 100.0) if candle_high > 0 else 0.0

        # ── DİLİM 1: RSI MOMENTUM & ÖN-KIRILIM PİSTİ (%20) ───────────────────
        # KULLANICI İLKESİ: 'Yükselmiş olanlar değil, yükselmeye en yakın adaylar yarışmalı!'
        # İdeal Erken Kalkış Bölgesi (RSI 46-58): Varlık dipte tabanını yapmış, yönünü yukarı çevirmiş,
        # önünde %5-%10 temiz yükseliş alanı (runway) olan gerçek patlamaya hazır adaydır.
        # RSI 65 üstü ise çoktan primlenmiş, tepeden maliyetlenme ve kâr satışı riski taşıyan varlıktır.
        # [ADİL YARIŞ R5] Eksik RSI artık 50 varsayılıp İDEAL bölge puanı almaz (nötr 0.40);
        # yay-gerilmiş dip adayı (RSI 40-46) 0.40 yerine 0.80 tabanı alır (aşağıda spring tespitinden sonra).
        _has_rsi = bool(m.get("rsi"))
        from services.engine import fair_rank as _fr
        rsi_raw = _fr.rsi_raw_value(rsi, _has_rsi)
        slice_rsi = rsi_raw * 20.0

        # Sıkışma / Yay Gerilme Ön-Tespiti (Henüz yükselmemiş dip cevherlerini koru)
        # ŞART: Taker XR kesinlikle satıcı baskılı olamaz (xray_ratio >= 0.95 ve cmf >= 0.0)
        is_spring_setup = (
            (-0.3 <= chg_pct <= 2.5)
            and (cmf >= 0.0 and xray_ratio >= 0.95)
            and (40.0 <= rsi <= 64.0)
            and is_green_candle
        )

        if rsi_raw != _fr.spring_floor(rsi_raw, rsi, is_spring_setup, _has_rsi):
            rsi_raw = _fr.spring_floor(rsi_raw, rsi, is_spring_setup, _has_rsi)
            slice_rsi = rsi_raw * 20.0

        # CMF Sürekli & Adil Normalizasyon (-0.25 ile +0.25 bandını 0.0 -> 1.0 arasına yumuşak haritalar)
        cmf_clamped = max(-0.25, min(0.25, cmf))
        cmf_raw = (cmf_clamped + 0.25) / 0.50  # -0.25 -> 0.0, 0.0 -> 0.50, +0.25 -> 1.0

        # Hacim Normalizasyonu (Adil, Kademeli ve VCP Destekli)
        if is_spring_setup and cmf >= 0.0:
            # Yay gerilmesinde (Wyckoff/VCP) sakin hacim + pozitif CMF = sessiz kurumsal birikimdir
            vol_raw = 0.80
        elif vol_ratio >= 3.0:
            vol_raw = 1.0
        elif vol_ratio >= 1.5:
            vol_raw = 0.50 + ((vol_ratio - 1.5) / 1.5) * 0.40  # 0.50 - 0.90
        elif vol_ratio >= 0.8:
            vol_raw = 0.25 + ((vol_ratio - 0.8) / 0.7) * 0.25  # 0.25 - 0.50
        else:
            vol_raw = max(0.05, vol_ratio * 0.25)

        # 5dk mum kırmızı ama günlük pozitifse hacmi sıfırlama, sadece %15 nefeslenme indirimi yap
        if not is_green_candle and chg_pct >= 0.0:
            vol_raw *= 0.85
        elif chg_pct < 0.0:
            vol_raw = min(vol_raw, 0.25)

        # ── PİYASA BAZLI HACİM AĞIRLANDIRMASI ────────────────────────────────
        # NASDAQ ve CRYPTO için hacim farklı anlam taşır.
        market_type = m.get("market", "CRYPTO")

        if market_type == "NASDAQ":
            # NASDAQ: RTH (16:30-23:00 TRT) dışında (pre/post market) hacim
            # güvenilmez. Pre-market düşük hacimde büyük fiyat hareketi = yanıltıcı.
            # Session bilgisi market_router'da m["session"] olarak taşınır.
            session = m.get("session", "RTH")
            if session in ("PRE_MARKET", "POST_MARKET"):
                # Pre/post market: hacim ağırlığını %60 düşür, CMF'e ağırlık ver
                # Kurumsal yönü (CMF) RTH açılışını tahmin eder, ham hacim değil.
                vol_weight = 0.40   # Hacim güvenilirlik düşük
                cmf_weight = 0.60   # CMF yön bilgisi daha değerli
                # Pre-market hacim spike'larını cezalandır (stop hunt riski)
                if vol_ratio > 2.0:
                    vol_raw = min(vol_raw, 0.55)  # 2x+ spike'ları sınırla
            else:
                # RTH: Standart ağırlık — kurumsal blok alımları burada okunur
                vol_weight = 0.65
                cmf_weight = 0.35
            m["volume_session_note"] = f"NASDAQ {session}: Hac%{int(vol_weight*100)} CMF%{int(cmf_weight*100)}"

        elif market_type == "CRYPTO":
            # CRYPTO 7/24 açık. Salt hacim balina yönünü vermez.
            # CMF burada daha kritik — negatif CMF ile yükselen hacim = dağıtım.
            # ABD seansı (16:30-23:00 TRT) aktifse hacim daha güvenilir.
            import datetime as _dt
            from zoneinfo import ZoneInfo as _ZI
            _now_tr = _dt.datetime.now(_ZI("Europe/Istanbul"))
            _hour_tr = _now_tr.hour
            is_us_session = (16 <= _hour_tr < 23)

            if is_us_session:
                # ABD seansı: Hacim + CMF eşit önemde
                vol_weight = 0.60
                cmf_weight = 0.40
                # [KONSEY v3 DÜZELTMESİ G2.6]: DEAD CODE DÜZELTMESİ
                # 'cmf_raw == 0.0' koşulu ASLA tetiklenmiyordu çünkü
                # CMF=0.0 → cmf_raw=0.5 (negatif değil).
                # Düzeltme: Gerçek negatif CMF (cmf < 0.0) kontrolü yapılıyor.
                if cmf < 0.0 and vol_raw >= 0.65:
                    vol_raw *= 0.65   # Yüksek hacim + negatif CMF → dağıtım riski, ceza!
                elif cmf < -0.05 and vol_raw >= 0.50:
                    vol_raw *= 0.55   # Kuvvetli negatif CMF + orta hacim → sert ceza!
            else:
                # Asia/Avrupa seansı: CMF daha baskın (hacim düşük, manipülasyon riski)
                vol_weight = 0.45
                cmf_weight = 0.55
                # Düşük seans + aşırı hacim spike'ı = wash trading şüphesi
                if vol_ratio > 3.0:
                    vol_raw = min(vol_raw, 0.70)
            m["volume_session_note"] = f"CRYPTO {'ABD' if is_us_session else 'ASYA/EU'}: Hac%{int(vol_weight*100)} CMF%{int(cmf_weight*100)}"

        else:
            # BIST veya diğer: Standart ağırlık
            vol_weight = 0.70
            cmf_weight = 0.30

        # Nihai Hacim+CMF dilim skoru (piyasaya özel ağırlıklar ile)
        slice_volume = ((vol_raw * vol_weight) + (cmf_raw * cmf_weight)) * 25.0

        # [R12] MTF kanıt dilimi: eski RSI(15m/1h HARMANI) + hacim/CMF(15m) dilimlerini (toplam 45 puan) değiştirir. Çifte sayım yok.
        _ev = mtf_ev.get(sym) if mtf_ev else None
        slice_mtf = 0.0
        if _ev and _ev.get("available"):
            slice_mtf = _mtf.score01(_ev) * 45.0
            m["mtf"] = {"composite": _ev["composite"], "layers": _ev["layers"], "coverage": _ev["coverage"], "trigger": _ev["trigger"],
                        "htf": _mtf.htf_context(_ev), "weights_mode": _ev["weights_mode"], "pts": round(slice_mtf, 2)}
            slice_rsi, slice_volume = 0.0, 0.0
        else:
            m["mtf"] = None


        # ── DİLİM 3: TEKNİK İNDİKATÖRLER (%20) ──────────────────────────────
        # ADX, Stoch K, SuperTrend, Gün içi fiyat pozisyonu
        tech_score = 0.0

        # ADX: Trend gücü (0-40 normalize)
        if   adx >= 40: adx_raw = 1.0
        elif adx >= 25: adx_raw = (adx - 25) / 15.0
        else:           adx_raw = adx / 50.0  # Zayıf trend
        # [R16] ADX yönsüzdür: güçlü DÜŞÜŞ trendi (SuperTrend aşağı) tam trend puanı almaz (düşen bıçak 'güçlü trend' sayılmasın).
        adx_raw *= (1.0 if supertrend_b else 0.3)
        tech_score += adx_raw * 0.35  # ADX dilim içi %35
        _not_falling = (chg_pct >= -0.5 and cmf >= 0.0)   # aşırı satım/dip ödülleri yalnız para çıkışı olmayan, düşüşü durmuş varlıkta tam

        # Stoch K: Aşırı satımdan çıkış ve ideal bölge
        if   stoch_k < 20:  stoch_raw = 0.7 if _not_falling else 0.35  # Aşırı satım (fırsat) — düşüş sürüyorsa 'fırsat' değil
        elif stoch_k < 50:  stoch_raw = 1.0  # İdeal bölge
        elif stoch_k < 70:  stoch_raw = 0.7  # Normal
        else:               stoch_raw = 0.2  # Aşırı alım
        tech_score += stoch_raw * 0.30  # Stoch dilim içi %30

        # SuperTrend: Trend yönü onayı
        tech_score += (1.0 if supertrend_b else 0.2) * 0.20  # SuperTrend dilim içi %20

        # Gün içi fiyat pozisyonu: Alt %30 = fırsat, Üst %70+ = riskli
        if high > low:
            pos_range = (price - low) / (high - low)
            if   pos_range <= 0.25: pos_raw = 1.0 if _not_falling else 0.5   # Dibe yakın = fırsat (yalnız düşüşü durmuşsa)
            elif pos_range <= 0.50: pos_raw = 0.75
            elif pos_range <= 0.75: pos_raw = 0.50
            else:                   pos_raw = 0.15  # Zirveye yakın = riskli
        else:
            pos_raw = 0.5
        tech_score += pos_raw * 0.15  # Pozisyon dilim içi %15

        slice_technical = tech_score * 20.0

        # ── DİLİM 4: GÜNLÜK FİYAT DEĞİŞİMİ (%10) ────────────────────────────
        # KULLANICI İLKESİ: Fiyatı çoktan fırlamış varlıklar değil, sıkışmış adaylar ödüllendirilir.
        if   -0.5 <= chg_pct <= 1.5:  chg_raw = 1.00  # 🎯 YAY GERİLDİ: Henüz primlenmedi, patlamaya en yakın!
        elif 1.5 < chg_pct <= 3.0:    chg_raw = 0.70  # Taze kırılım başladı (kabul edilebilir)
        elif 3.0 < chg_pct <= 5.0:    chg_raw = 0.25  # Zaten ısındı / Kâr satışı riski
        elif chg_pct > 5.0:           chg_raw = 0.05  # Geç kalındı / FOMO kalkanı (Trene sondan binme)
        elif -2.0 <= chg_pct < -0.5:  chg_raw = 0.35  # Taban arayışı / konsolidasyon
        else:                         chg_raw = 0.00  # Sert düşüş / kanama
        slice_change = chg_raw * 10.0

        # ── DİLİM 5: ML GEÇMİŞİ / DENEYİM HAFIZASI (%15) ────────────────────
        # [KONSEY DÜZELTMESİ Ajan-7]: SİMETRİK ML CEZASI
        # Yeni varlıklar (< 5 işlem): Nötr 0.50 — ne ödül ne ceza.
        # Deneyimli başarılı varlıklar: Tam ödül (0.5 → 1.0)
        # Deneyimli başarısız varlıklar: Gerçek ceza (0.5 → 0.0) — artık nötr arkasına saklanamaz
        ai_bonus = 0.0
        if ai_data and "confidence_score" in ai_data and historical_sample >= 5:
            raw_conf = float(ai_data["confidence_score"])
            # Deneyim olgunluğu: 10 işlemden sonra tam ağırlık
            sample_factor = min(1.0, historical_sample / 10.0)
            # ML başarısını 0→1 arası normalize et (50% nötr, 100% tam)
            ml_raw = ((raw_conf - 50.0) / 50.0) * sample_factor  # -1.0 → +1.0
            # 0.0→1.0 arası dönüştür — negatif değer GEÇERLİ (başarısız geçmişin cezası)
            ml_normalized = max(0.0, min(1.0, 0.5 + ml_raw * 0.5))
            ai_bonus = ml_normalized
            if ml_normalized > 0.7:
                m["reason"] += f" | 🧠 ML:✅ ({historical_sample} geçmiş)"
            elif ml_normalized < 0.3:
                m["reason"] += f" | 🧠 ML:⚠️ ({historical_sample} geçmiş)"
        else:
            # Yeni varlık (< 5 işlem): Tamamen nötr — ceza yok, ödül de yok
            ai_bonus = 0.5
        slice_ml = ai_bonus * 15.0

        # ── DİLİM 6: VERİ KALİTESİ (%10) ────────────────────────────────────
        # İndikatör kapsama oranı + veri tazeliği
        # Kapsama: ne kadar indikatör dolu (0→1)
        # Tazelik: son 30s mükemmel, 90s kabul edilebilir, üstü zayıf
        if   data_age <= 30:  freshness_raw = 1.0
        elif data_age <= 60:  freshness_raw = 0.85
        elif data_age <= 90:  freshness_raw = 0.65
        else:                 freshness_raw = 0.20

        # Kapsama %60, Tazelik %40 (dilim içi ağırlık)
        slice_quality = ((ind_cov * 0.60) + (freshness_raw * 0.40)) * 10.0

        # ── NİHAİ SKOR: 6 DİLİMİN ORANSAL TOPLAMI ───────────────────────────
        base_raw_score = (
            slice_mtf        +  # %45 (MTF kanıt) — varsa RSI+Hacim/CMF dilimlerinin yerine
            slice_rsi        +  # %20
            slice_volume     +  # %25
            slice_technical  +  # %20
            slice_change     +  # %10
            slice_ml         +  # %15
            slice_quality       # %10
        )
        
        # ── KÂR POTANSİYELİ VE KOŞU YOLU (RUNWAY HESABI - ADMİN DİREKTİFİ) ──
        raw_atr = float(m.get("atr") or 0.0)
        atr_pct = float(m.get("atr_pct") or 0.0)
        if atr_pct <= 0 and price > 0 and raw_atr > 0:
            atr_pct = (raw_atr / price) * 100.0
        elif atr_pct <= 0:
            atr_pct = 2.5

        resistance_gap = ((high - price) / price * 100.0) if (high > price and price > 0) else 0.0
        runway_pct = max(round(atr_pct * 2.2, 1), round(resistance_gap, 1))
        if high > low and price > 0 and (price - low) / (high - low) > 0.85:
            runway_pct = min(runway_pct, max(0.5, round(resistance_gap, 1)))
        m["runway_pct"] = runway_pct
        # [R13] GERÇEK YOL: saatlik tepe (resistance_gap) direnç değil; üstteki 4s/1g EMA200 duvarı + 48 sa salınım tepesi + ATR payı.
        # Salınım duvarı arka plan önbelleğinden okunur (ağ beklenmez); yoksa None = ölçülemedi, ceza yok.
        _rmtf = m.get("mtf_raw") or {}
        _swing = None
        if market == "CRYPTO" and str(sym).upper().endswith("USDT") and price > 0:
            try:
                from services.engine.wall_cache import wall_cache as _wc
                _swing = _wc.get(sym, price)
                _wc.request(sym)
            except Exception:
                _swing = None
        _rr = _fr.real_runway(atr_pct, _rmtf.get("dist_ema200_4h"), _rmtf.get("dist_ema200_1d"), _swing)
        m["runway_real"], m["runway_wall"], m["runway_wall_swing"] = _rr["room"], _rr["wall"], _rr["wall_swing"]
        _wall_ok = _rr["wall_ema"] is None or _rr["wall_ema"] >= 2.5      # fiyat 4s/1g EMA200 duvarının hemen altındaysa 'önü açık' denmez (salınım duvarı VCP/füzeyi engellemez)

        # 🚨 KESİN ÖLÜMCÜL TUZAK TESPİTİ (MAL DAĞITIMI / BALİNA BOŞALTIMI):
        # Fiyat yeşil olsa bile Taker Satıcılar ezici çoğunluktaysa veya aşırı satış hacmi varsa tuzaktır.
        is_deadly_trap = (xray_ratio <= 0.80 and chg_pct >= 0.5 and vol_ratio >= 1.4) or (vol_ratio >= 2.0 and xray_ratio <= 0.72)

        # ══════════════════════════════════════════════════════════════════════
        # YÜKSEK KONSEY: TEKİL OTORİTER SEMANTİK DURUM MAKİNESİ
        # KULLANICI DİREKTİFİ: "asla bir varlık iğne öncesi veya yüksekten alınmayacak . 
        # erken yükselmeye en yakın aday podyumda listelenecek!"
        # ══════════════════════════════════════════════════════════════════════

        # ⏸️ GEÇ KALINMIŞ MOMENTUM / TEPEDEN ALMA / İĞNE TUZAĞI TESPİTİ
        # Fiyat çoktan primlenmişse (>%1.8), RSI şişmişse (>56), zirveden iğne atmışsa (>%1.2)
        # veya gün içi aralığın tavanındaysa (>%68) KESİNLİKLE PODYUMUN TEPESİNE GEÇEMEZ!
        pos_in_candle = ((price - low) / (high - low)) if (high > low and price > 0) else 0.5
        # [F7] İVME: son 1s/4s'te zaten fırlamış varlık, günlük değişimi küçük görünse bile 'erken' değildir (günlük % tek başına yanıltır).
        _raw = m.get("mtf_raw") or {}
        # [BANT] eşikler varlığın oynaklığına / piyasa yönüne göre ölçeklenir; kripto alt'larda BTC yükselişteyken 4s ivme ALT/BTC paritesiyle ölçülür.
        _band = _db.band(m.get("vol_d"), m.get("market"), _vol_refs, (_tape or {}).get(m.get("market")))
        _c4_rel = _db.btc_relative_4h(_raw.get("chg_4h"), sym, m.get("market"), _band)
        _band["btc_adj"] = _c4_rel is not None and _raw.get("chg_4h") is not None and abs(_c4_rel - float(_raw.get("chg_4h"))) > 1e-6
        m["band"] = _band
        accel_list = _fr.accel_reasons(_raw.get("chg_1h"), _c4_rel, None, m.get("market") or "CRYPTO", scale=_band["scale"])
        # KIYAS: eski sabit kural (ölçek 1.0, mutlak 4s) ne derdi? Tahta raporu bandın kâra katkısını buradan ölçer.
        m["accel_static"] = _fr.accel_reasons(_raw.get("chg_1h"), _raw.get("chg_4h"), None, m.get("market") or "CRYPTO")
        is_accelerated = bool(accel_list)
        m["accel"] = accel_list
        _tp_ = _rs_ = _sq_ = _cat_ = None
        tape_block = False
        if _es is not None:
            _tp_ = _tape.get(m.get("market"))
            _rs_ = _es.relative_strength(_raw.get("chg_4h"), _tp_)
            _sq_ = _es.squeeze_tracker.evidence(sym, m.get("bb_width"), _bb_by_mkt.get(m.get("market")))
            _cat_ = _es.catalyst((m.get("mtf") or {}).get("trigger"), _raw)
            tape_block = _es.tape_blocks(_tp_, _rs_)
        _sq_ok = (_sq_ or {}).get("ok")
        is_late_fomo = (
            chg_pct > 1.8 
            or rsi > 56.0 
            or peak_drawdown_pct > 1.2
            or pos_in_candle > 0.68
            or is_accelerated
        )

        # 💎 1. VCP SIKIŞMASI (YAY GERİLDİ - EN ÖNCELİKLİ PODYUM #1 ADAYI)
        # Fiyat henüz primlenmemiş (-0.8 ile +1.5 arası), CMF veya XR para girişini onaylıyor,
        # RSI 36-54 bandında (şişmemiş), üst fitil/iğne yok (<=%1.2) ve önünde en az %4 temiz runway var!
        is_coiled_spring = (
            (-0.8 <= chg_pct <= 1.5)
            and (cmf >= 0.01 or xray_ratio >= 1.04)
            and (36.0 <= rsi <= 54.0)
            and peak_drawdown_pct <= 1.2
            and pos_in_candle <= 0.65
            and runway_pct >= 4.0
            and _wall_ok
            and not is_deadly_trap
            and not is_accelerated
            and _sq_ok is not False          # [F9] ölçüldü ve sıkışma YOK (bant geniş): düz duran her varlık 'yay gerildi' değildir
            and _cat_ is not False           # [F10] ölçüldü ve katalizör YOK (5dk hacim/CMF sönük)
            and not tape_block               # [F8] piyasa zayıfken piyasadan iyi olmayan aday yay sayılmaz
        )

        # 🚀 2. TAZE ERKEN KIRILIM (Sadece taze dip kırılımında, RSI<=55 ve Chg<=1.6 iken geçerli!)
        is_early_missile = (
            vol_ratio >= 1.5
            and (xray_ratio >= 1.10 or cmf >= 0.04)
            and (45.0 <= rsi <= 55.0)
            and (0.2 <= chg_pct <= 1.6)
            and is_green_candle
            and peak_drawdown_pct <= 1.2
            and pos_in_candle <= 0.65
            and runway_pct >= 4.0
            and _wall_ok
            and not is_deadly_trap
            and not is_coiled_spring
        )

        is_accumulating = (
            (cmf >= 0.04 and vol_ratio >= 1.1 and chg_pct >= -0.5 and chg_pct <= 1.6 and 40.0 <= rsi <= 55.0 and is_green_candle)
            and not is_early_missile
            and not is_coiled_spring
            and not is_deadly_trap
        )

        is_relative_strength = (
            (chg_pct >= 0.2 and chg_pct <= 1.8 and is_green_candle and cmf >= -0.02 and peak_drawdown_pct <= 1.5)
            and not is_early_missile
            and not is_coiled_spring
            and not is_accumulating
            and not is_deadly_trap
        )

        is_healthy_pullback = (
            (chg_pct >= -1.5 and cmf >= -0.03 and (supertrend_b or data.get("ema_golden_cross", False) or cmf > 0.02))
            and not is_early_missile
            and not is_coiled_spring
            and not is_accumulating
            and not is_relative_strength
            and not is_deadly_trap
        )

        # DEVAM adayı: geç-kalma kapısına takılan ama ölçülü akışla sürenler (VCP/FÜZE/BİRİKİM zaten ayrı dallarda)
        _cl = _db.scaled_cont_limits(_fr.cont_limits(), _band)
        # Mikro (5 dk) akış kanıtı + yön: dakikalık mumun rengi gürültüdür (+%7 yükselen 'kırmızı mum' sayılıp eleniyordu) -> yön 1 saatlik değişimden.
        _flow_micro = _fr.micro_flow(_raw.get("volr_5"), _raw.get("cmf_5"))
        _c1h = _raw.get("chg_1h")
        _cont_green = bool(is_green_candle) if _c1h is None else (_c1h >= -0.5)
        # Duvarın hemen altında hacimli+para girişli yükselen = kırılım adayı: duvar tek başına eleme sebebi değil (ATR payının %60'ı yol).
        _room_eff, _breakout_try = _fr.breakout_runway(_rr, _flow_micro, _cl["min_runway"])
        m["breakout_try"] = bool(_breakout_try)
        _accel_wide = bool(_fr.accel_reasons(_raw.get("chg_1h"), _c4_rel, None,
                                             m.get("market") or "CRYPTO", scale=_cl["accel_scale"] * _band["scale"]))
        _cont_args = dict(
            chg_pct=chg_pct, rsi=rsi, peak_drawdown_pct=peak_drawdown_pct, pos_in_candle=pos_in_candle,
            runway_pct=_room_eff, vol_ratio=vol_ratio, cmf=cmf, xray_ratio=xray_ratio,
            is_green_candle=_cont_green, is_trap=is_deadly_trap, tape_block=tape_block, limits=_cl,
            accel_wide=_accel_wide, flow_micro=_flow_micro)
        is_continuation = bool(is_late_fomo and not is_coiled_spring and not is_early_missile and _fr.is_continuation(**_cont_args))
        # 'Neden elendi' (yalnız geç-kalma kapısına takılıp DEVAM olamayanlar): panel şeridi + kapı bazlı kaçırma sayacı
        m["cont_fail"] = (_fr.continuation_diagnosis(**_cont_args, accel_txt=",".join(accel_list))
                          if (is_late_fomo and not is_coiled_spring and not is_early_missile and not is_continuation) else [])

        # ── TEKİL OTORİTER ATAMA (BİR VARLIK SADECE VE SADECE TEK ROZET VE DİREKTİF ALIR) ──
        if is_deadly_trap:
            semantic_badge = "🚨 TUZAK"
            semantic_directive = f"🚨 Dağıtım uyarısı: Fiyat yeşil ama taker satış baskın (XR: {xray_ratio:.2f}); teyit bekleniyor, giriş yok."
            semantic_phase = "TRAP_DISTRIBUTION"
            tier = 0
            state_bonus = -25.0
            decision = "BLOCK"
            m["decision_gate"] = "BLOCKED"

        elif chg_pct <= -3.0 or (chg_pct < -1.5 and vol_ratio >= 1.8 and cmf < -0.05):
            semantic_badge = "🩸 SATIŞ BASKISI"
            semantic_directive = f"🩸 Satıcı Hakimiyeti (%{chg_pct:+.2f}): Tahtada düşüş baskısı var, destek oluşumu bekleniyor."
            semantic_phase = "PANIC_DUMP"
            tier = 0
            state_bonus = -20.0
            decision = "WAIT"

        elif is_continuation:
            # 📈 DEVAM MOMENTUMU: yükselmiş AMA kâr-alma/tükenme belirtisi yok, alım akışı baskın, önünde yol var.
            # Eskiden tek bir OR kapısı (chg>1.8 | RSI>56 | konum>0.68) bunları 'GEÇ KALINDI' yapıp yarıştan eliyordu.
            semantic_badge = "📈 DEVAM MOMENTUMU"
            semantic_directive = (f"📈 Yükseldi (%{chg_pct:+.1f}) ama bitmedi: XR {xray_ratio:.2f} | CMF {cmf:.2f} | Hacim {vol_ratio:.1f}x | "
                                  f"İğne yok (%{peak_drawdown_pct:.1f}) | Önü açık +%{_rr['room']:.1f} — erken adaylarla skorla yarışır.")
            semantic_phase = "CONTINUATION"
            tier = 2
            state_bonus = +10.0   # BİRİKİM(+12)/FÜZE(+16)/VCP(+25) altında: aynı kanıtta 'daha erken' olan önde kalır
            decision = "BUY"

        elif is_late_fomo and not is_coiled_spring:
            # ⏸️ TEPEDEN ALMA & İĞNE TUZAĞI ENGELİ: Podyuma ASLA giremez!
            semantic_badge = "⏸️ GEÇ KALINDI / DÜZELTME"
            semantic_directive = f"⏸️ Düzeltme Bekleniyor (%{chg_pct:+.1f} | RSI {rsi:.1f} | İğne: %{peak_drawdown_pct:.1f}): Varlık primlendi veya tepeye yakın, tepeden alım kesinlikle kilitli."
            semantic_phase = "LATE_MOMENTUM"
            tier = 1
            state_bonus = -15.0
            decision = "WAIT"

        elif is_coiled_spring:
            # 💎 1 NUMARALI ŞAMPİYON ADAYI: FİYAT HENÜZ GİTMEDİ, YAY GERİLDİ!
            semantic_badge = "💎 VCP SIKIŞMASI"
            semantic_directive = f"💎 Yay Gerildi: CMF {cmf:.2f} Para Girişi | XR {xray_ratio:.2f} | Henüz Gitmedi (%{chg_pct:+.1f}) | Patlamaya En Yakın Aday!"
            semantic_phase = "COILED_SPRING"
            tier = 4  # En üst rütbe! Podyumun mutlak 1 numarası
            state_bonus = +25.0
            decision = "BUY"
            try:
                if m.get("decision_gate") != "ALLOW_ENTRY":
                    raise LookupError("veri kapısı kapalı: düşünce akışına mesaj yazılmaz")   # DATA_BLOCKED varlık 'sıkışma/kırılım' mesajı üretmesin
                from services.engine.bot_thought_stream import bot_thought_stream
                bot_thought_stream.add_throttled(
                    "💎 SIKIŞMA PATLAMASI", sym,
                    f"Komutanım, {sym} tahtasında yay sonuna kadar gerildi! Henüz yükselmedi (Chg: %{chg_pct:+.1f}), CMF ({cmf:.2f}) ve XR ({xray_ratio:.2f}) ile patlamaya en yakın 1. aday!",
                    "SUCCESS", cooldown_sec=600, category_cooldown_sec=120
                )
            except Exception:
                pass

        elif is_early_missile:
            semantic_badge = "🚀 ERKEN FÜZE"
            semantic_directive = f"🚀 Taze Kırılım: Hacim {vol_ratio:.1f}x | Taker XR {xray_ratio:.2f} | RSI {rsi:.1f} (Önü Açık +%{runway_pct:.1f})"
            semantic_phase = "EARLY_EXPLOSION"
            tier = 3
            state_bonus = +16.0
            decision = "BUY"
            try:
                if m.get("decision_gate") != "ALLOW_ENTRY":
                    raise LookupError("veri kapısı kapalı: düşünce akışına mesaj yazılmaz")   # DATA_BLOCKED varlık 'sıkışma/kırılım' mesajı üretmesin
                from services.engine.bot_thought_stream import bot_thought_stream
                bot_thought_stream.add_throttled(
                    "🚀 TAZE KIRILIM", sym,
                    f"Komutanım, {sym} taze kırılımla kalkışta! Hacim {vol_ratio:.1f}x, Taker Alış XR: {xray_ratio:.2f}. Önü açık (+%{runway_pct:.1f})!",
                    "SUCCESS", cooldown_sec=600, category_cooldown_sec=120
                )
            except Exception:
                pass

        elif is_accumulating:
            semantic_badge = "🌟 KURUMSAL BİRİKİM"
            semantic_directive = f"🌟 Para Girişi: CMF {cmf:.2f} akışı ile kurumsal birikim teyitli (Hacim {vol_ratio:.1f}x)"
            semantic_phase = "ACCUMULATION"
            tier = 2
            state_bonus = +12.0
            decision = "BUY"

        elif is_relative_strength:
            semantic_badge = "🛡️ GÖRECELİ GÜÇ"
            semantic_directive = f"🛡️ Güçlü Duruş: Piyasa satıcılıyken yeşil kalan öncü aday (+%{chg_pct:.1f})"
            semantic_phase = "RELATIVE_STRENGTH"
            tier = 2
            state_bonus = +8.0
            decision = "BUY"

        elif is_healthy_pullback:
            semantic_badge = "⏸️ SAĞLIKLI DÜZELTME"
            semantic_directive = f"⏸️ Destek Testi (%{chg_pct:+.1f}): Ana trend pozitif, nefeslenme ve güç toplama aşaması."
            semantic_phase = "PULLBACK"
            tier = 1
            state_bonus = +2.0
            decision = "WAIT"

        else:
            semantic_badge = "👁️ İZLEMEDE"
            semantic_directive = f"👁️ Konsolidasyon: RSI {rsi:.1f} | Yön ve hacim teyidi bekleniyor."
            semantic_phase = "NEUTRAL"
            tier = 1
            state_bonus = 0.0
            decision = "WAIT"

        # [F8] PİYASA YÖNÜ KAPISI: RISK_OFF tahtada piyasa medyanından açıkça iyi olmayan aday podyuma çıkamaz (rütbe 1, 'TAPE_BLOCK').
        if tape_block and tier >= 2:
            semantic_badge = "🌊 PİYASA ZAYIF"
            semantic_directive = (f"🌊 Piyasa yönü zayıf (4s medyan %{(_tp_ or {}).get('median_4h')}, yükselen oranı {(_tp_ or {}).get('breadth')}): "
                                  f"rölatif güç yetersiz (RS {_rs_}), aday bekletiliyor.")
            semantic_phase = "TAPE_BLOCK"
            tier = 1
            state_bonus = min(state_bonus, 0.0)
            decision = "WAIT"

        # [ADİL YARIŞ R5-F1] Veri kapısı kapalı varlık, semantik rütbesi ne olursa olsun podyumda yer alamaz.
        _tier_before_gate = tier
        tier = _fr.gate_tier(tier, m.get("decision_gate", "ALLOW_ENTRY"))
        if tier != _tier_before_gate:
            decision = "WAIT"

        # ── SKOR VE HİSTEREZİS DÜZELTME (ANALİZ FELCİ VE UÇURUM CEZALARI KALDIRILDI) ──
        # [R16] DÜŞEN BIÇAK: PANIC eşiğine (-%3) varmamış ama hâlâ sert düşen (-%1.5 altı) NEUTRAL/PULLBACK varlık, aşırı-satım ve gün-dibi
        # 'fırsat' puanlarıyla tier-1 listesinin tepesine çıkıyordu (RISK_OFF'ta liste düşenlerle doluyordu). Yükselmeye yakınlık ölçüsüne ters:
        # sınırlı ceza. TAHMİN (ters ödüller kanıtla ayrıca ele alınacak); ölçülü ve yalnız tier<=1.
        if tier == 1 and chg_pct < -1.5 and semantic_phase in ("NEUTRAL", "PULLBACK"):
            state_bonus -= 8.0
        raw_score = base_raw_score + state_bonus

        # Asimetrik Hızlı Reaksiyon (Düşüşte anlık tepki, yükselişte 2 barlık teyit)
        if sym not in _score_history:
            _score_history[sym] = []
        prev_scores = _score_history[sym]
        if prev_scores and raw_score < prev_scores[-1]:
            smoothed_score = raw_score
            _score_history[sym] = [raw_score]
        else:
            _score_history[sym].append(raw_score)
            if len(_score_history[sym]) > 2:
                _score_history[sym].pop(0)
            smoothed_score = sum(_score_history[sym]) / float(len(_score_history[sym]))

        # ── [KONSEY DÜZELTMESİ Ajan-4]: RUNWAY ÇIFTE OY ELİMİNASYONU ──────────────
        # Tier=3 (ERKEN FÜZE/VCP) zaten state_bonus içinde +16/+18 aldı.
        # Runway bonusu artık YALNIZCA Tier=2 (BIRIKIM/GÖRECELI_GÜÇ) için çalışır.
        # Bu sayede ERKEN FÜZE çifte ödüllenmez, VCP ile adil rekabet edilir.
        # [R16] teşvik GERÇEK yola (ATR+duvarlar) bakar: eski runway_pct oynaklığın kendisini 'yol' sayıyordu (ATR>=%1.8 olan herkes geçiyordu).
        if _rr["room"] >= 5.0 and tier == 2:
            smoothed_score += 4.0  # Tier-2 için runway teşvik (Tier-3 zaten max bonus aldı)
        elif _rr["room"] >= 5.0 and tier == 3:
            smoothed_score += 1.5  # Sembolik onay — çifte ödül değil
        elif runway_pct < 3.0 and tier <= 1:
            smoothed_score *= 0.90  # Sadece düşük tier ve dar runway'de indiri — adil

        # [R16] Eski 'tutarlılık +3' (2 TUR ~ saniyeler; gerçek zamanda anlamsızdı) KALDIRILDI: aynı kanıt aşağıdaki duvar-saatli KALICILIK
        # puanıyla (+2/+3) zaten ödüllendiriliyor (çifte sayım + sıralama histerezisi: eski lider en fazla +8.5 alıyordu).

        # [R13] KALICILIK (duvar saati): kesintisiz podyum-uygun süre >= 2 dk +2, >= 5 dk +3. Tek tur spike bonus almaz.
        try:
            from services.engine.persistence import persistence as _pers
            _pt = _pers.touch(sym, bool(tier >= 2 and m.get("decision_gate") == "ALLOW_ENTRY" and semantic_phase not in _fr.LATE_PHASES))
            smoothed_score += _pt["bonus"]
            m["persist_s"] = _pt["age_s"]
            m["persist_bonus"] = _pt["bonus"]
        except Exception:
            m["persist_s"] = 0.0
        # [R14] ÖĞRENİLMİŞ HÜCRE PUANI: tahta etiketlerinden (faz/kalıcılık/gerçek yol/seans/piyasa yönü) kanıtlı kötü -3 / kanıtlı iyi +2, [-6,+4].
        # Kanıt yoksa 0. Hücre kapatılmaz (keşif sürer); yalnız kripto (etiket kaynağı Binance).
        m["cell_pts"] = 0.0
        if market == "CRYPTO" and tier >= 1:
            try:
                from services.engine import board_learner as _bl
                m["cell_pts"] = _bl.cell_points(_bl.dims_of({"phase": semantic_phase, "persist_s": m.get("persist_s"), "runway_real": m.get("runway_real"),
                                                             "tape": (_tp_ or {}).get("state"), "ts": time.time()}))
                smoothed_score += m["cell_pts"]
            except Exception:
                m["cell_pts"] = 0.0

        # [ADİL YARIŞ R5-F6] Darwin bonusu FOMO tavanlarından ÖNCE eklenir (tavan delinmez).
        # ── [DARWINİSTİK ÖĞRENME KAPALI DEVRE MUTASYONU] ──────────────────────
        # Her 2 saatte bir podyum adaylarının kâr/zarar performansına göre
        # 'data/darwin_learned_weights.json' dosyasından okunan aktif bonus/cezalar.
        darwin_boost = _fr.clamp_darwin_boost(_get_darwin_learned_boost(sym, market_name=m.get("market") or ""))  # sınırlı [-8,+5]
        smoothed_score += darwin_boost
        # [F11] Rölatif güç (4s, grup medyanına göre): sınırlı ±3 puan. Piyasadan iyi giden aday öne, geri kalan arkaya.
        _rs_pts = _es.rs_points(_rs_) if _es is not None else 0.0
        smoothed_score += _rs_pts
        # [R9] GERÇEK HABER PAYI: sembol bazlı gerçek haber (Yahoo/Google/KAP haberleri). Sınırlı [-4,+3], kanıt şartlı
        # (>=2 bilgilendirici haber, >=2 kaynak); haber yoksa 0. Tier kapısını değiştirmez; FOMO tavanından ÖNCE eklenir.
        try:
            from services.engine.symbol_news import symbol_news as _sn
            _nw = _sn.get(sym)
        except Exception:
            _nw = {"scanned": False, "items": [], "pts": 0.0, "score": 0.0, "n": 0, "sources": [], "evidence_ok": False}
        smoothed_score += _nw["pts"]
        # [R12] MUAZZAM TETİK sıralama desteği: yalnız (a) tetik, (b) ÖLÇÜLMÜŞ piyasa (kripto), (c) rütbe 2+ / giriş izni var / geç kalınmamış.
        # Düşen (PANIC_DUMP), tuzak veya geç kalınmış varlık 'hacim sıçraması' yaşasa da destek ALMAZ (rütbe 0/1 kapısı korunur).
        if m.get("mtf"):
            _trg = m["mtf"]["trigger"]
            _trg["actionable"] = bool(tier >= 2 and m.get("decision_gate") == "ALLOW_ENTRY" and semantic_phase not in _fr.LATE_PHASES)
            m["mtf"]["boost_pts"] = round(_mtf.TRIGGER_BOOST * 45.0, 2) if _mtf.boost_active({"trigger": _trg}) else 0.0
            smoothed_score += m["mtf"]["boost_pts"]
        m["news_scanned"] = bool(_nw["scanned"])
        m["news_n"] = _nw["n"]
        m["news_score"] = _nw["score"] if _nw["evidence_ok"] else None
        m["news_pts"] = _nw["pts"]
        m["news_sources"] = _nw["sources"]
        m["news_top"] = (_nw["items"][0]["title"][:110] if _nw["items"] else None)
        # SOSYAL NABIZ (Reddit/Bluesky/Telegram; news_pulse): yalnız GÖZLEM alanı — puana eklenmez, tahta kaydına yazılır (kanıt ölçümü)
        _xs = _external_signals().get(str(sym).upper()) or {}
        m["social_pulse"] = _xs.get("social")
        m["news_pulse"] = _xs.get("news")
        if darwin_boost > 0:
            m["reason"] += f" | 🧬 DARWIN: 🏆+{darwin_boost:.1f}p"
        elif darwin_boost < 0:
            m["reason"] += f" | 🧬 DARWIN: ❌{darwin_boost:.1f}p"

        # Zirveden Satış / İğne Düzeltmesi (Yumuşak %15)
        if peak_drawdown_pct > 3.0:
            smoothed_score *= 0.85

        # Aşırı Prim / FOMO Koruması (RSR Kalkanı: Tepeden alımı engelle)
        smoothed_score = _fr.apply_fomo_caps(smoothed_score, chg_pct / float((m.get("band") or {}).get("scale") or 1.0))

        # Sahte Kırılım riski varsa hafif törpü
        if risk_block_reason and ("Sahte" in risk_block_reason or "Fake" in risk_block_reason):
            smoothed_score *= 0.85

        ranking_score = round(max(5.0, min(95.0, smoothed_score)), 1)
        confidence_score = ranking_score
        rank_key = smoothed_score      # [R5-F2] kırpılmamış: 95 tavanında eşit görünen adaylar ayrışır

        # [KONSEY v3 DÜZELTMESİ G4.8]: DEADLY_TRAP için sert skor tavanı
        # TUZAK tespitinde base_raw skoru yüksek olsa bile skor 30'u geçemez.
        # Aksi hâlde yüksek RSI+CMF+hacimli bir tuzak varlık 46+ puanla listede görünüyor.
        if semantic_phase == "TRAP_DISTRIBUTION":
            ranking_score = min(ranking_score, 28.0)
            confidence_score = ranking_score
            rank_key = min(rank_key, 28.0)

        # Sadece gerçek veri kesintisi durumunda skor bloke edilir
        if m.get("decision_gate") == "DATA_BLOCKED":
            ranking_score = 0.0
            confidence_score = 0.0
            rank_key = 0.0
            # (decision_gate=="BLOCKED" = ölümcül tuzak: giriş kapalı kalır ama skor yukarıdaki 28 tavanıyla görünür; eskiden 0'a ezilip tavan ölü koddu)
            # Bloklu satır 'Konsolidasyon / yön bekleniyor' gibi sahte bir piyasa yorumu taşımaz: gerçek neden (eksik veri) görünür.
            _miss_txt = ", ".join(m.get("missing_fields") or []) or "güncel anlık görüntü"
            semantic_badge = "⛔ VERİ EKSİK"
            semantic_directive = f"⛔ Veri eksik ({_miss_txt}): güven puanı hesaplanamadı, adil yarışa alınmadı."

        # Nihai Otoriter Alanları Yaz (Tekil ve Sarsılmaz)
        m["badge"] = semantic_badge
        m["reason"] = semantic_directive
        m["momentum_phase"] = semantic_phase
        m["tier"] = tier
        m["decision"] = decision
        m["ranking_score"] = ranking_score
        m["confidence_score"] = confidence_score
        m["is_green_candle"] = is_green_candle
        m["peak_drawdown_pct"] = peak_drawdown_pct
        m["rank_key"] = round(rank_key, 3)
        m["darwin_boost"] = round(float(darwin_boost), 3)   # Darwin öğrenme kontrol kolu: bonus çıkarılmış puanı hesaplayabilsin
        # [R5] Ölü bayraklar düzeltildi: VCP rütbesi 4'tür (eskiden ==3 -> hep False); is_late_fomo hiç saklanmıyordu.
        m["is_coiled_spring"] = bool(tier == 4 and semantic_phase == "COILED_SPRING")
        m["is_late_fomo"] = bool(is_late_fomo and not is_coiled_spring and semantic_phase != "CONTINUATION")
        m["is_continuation"] = bool(semantic_phase == "CONTINUATION")
        m["podium_eligible"] = _fr.podium_eligible(m)
        # FLASH ÖNCELİĞİ (18 Eki 2026; ölçüm: son 4 gün, 150 bağımsız sembol-gün kümesi, %0.4 maliyet, +%4/-%2): yalnız-podyum net -%0.87 (t=-7.6; 4 günün 4'ünde
        # negatif), flash -%0.14; fark +%0.73 (Welch t=2.88; günlerin 2/4'ünde flash üstün). Kanıt DESTEKLEYİCİ ama sağlam değil ve MUTLAK kâr yok;
        # bu yüzden yalnız GÖRELİ sıralama + kapatılabilir ayar (FLASH_RANK_PRIORITY). Veto'lar (veri bloklu, olasılık alanı çöktü) flash'ı da bağlar.
        # Klasik podyum bilgisi (classic_podium) korunur: ölçüm 'yalnız-podyum' ile 'flash'ı karıştırmasın.
        m["classic_podium"] = bool(m["podium_eligible"] and not m.get("is_late_fomo"))
        try:
            from services.engine.flash_lane import is_flash_row as _isf0
            m["is_flash"] = bool(_isf0(m))
            if (m["is_flash"] and getattr(_shadow_cfg, "flash_rank_priority", True) and not m.get("is_reversal")
                    and str(m.get("market")) == "CRYPTO" and m.get("decision_gate") == "ALLOW_ENTRY"):
                m["flash_priority"] = True
                if not m["classic_podium"]:
                    m["flash_override"] = True               # klasik kural eliyordu (geç kalınmış / rütbe barajı); flash önceliğiyle podyuma alındı
                    m["was_late"] = bool(m.get("is_late_fomo"))
                    m["podium_eligible"] = True
                    m["is_late_fomo"] = False
        except Exception:
            m["is_flash"] = False
        # GEÇ-KALMA KAPISI (services/engine/late_gate): 'geç kalınmış' ama önünde >= %3 gerçek yol olan kripto adayı yarışa geri alınır;
        # mod (DENEME / GEVŞEK / SIKI) botun kendi arena sonuçlarıyla otomatik değişir. Veto'lar (olasılık alanı vb.) sonra yine uygulanır.
        try:
            from services.engine import late_gate as _lg
            _lg.apply(m)
        except Exception:
            m["late_runway"] = False
        # Erken-sinyal kanıt alanları (köprüye ve arena karnesine de gider)
        m["tape"] = (_tp_ or {}).get("state")
        m["tape_block"] = bool(tape_block)
        m["rs_4h"] = _rs_
        m["squeeze_pct"] = (_sq_ or {}).get("pct")
        m["squeeze_min"] = (_sq_ or {}).get("minutes")
        m["squeeze_src"] = (_sq_ or {}).get("src")
        m["catalyst"] = _cat_
        _clow = float(m.get("candle_low") or 0.0)
        _swing = ((price - _clow) / price * 100.0) if (_clow > 0 and price > _clow) else None
        m["plan"] = _es.exit_plan(m.get("atr_pct"), m.get("market") or "CRYPTO", _sq_ok, _swing) if _es is not None else None

        # Dilim dağılımını sakla
        m["score_breakdown"] = {
            "news_pts": m.get("news_pts", 0.0),
            "mtf_evidence":  round(slice_mtf, 2),
            "rsi_momentum":  round(slice_rsi, 2),
            "volume_cmf":    round(slice_volume, 2),
            "technical":     round(slice_technical, 2),
            "price_change":  round(slice_change, 2),
            "ml_history":    round(slice_ml, 2),
            "data_quality":  round(slice_quality, 2),
            # Karar izi (decision trace) için tabanın ÜSTÜNE eklenen kalemler: panel 'Neden bu sırada?' ve Co-Pilot bunları okur
            "state_bonus":   round(state_bonus, 2),
            "darwin":        round(darwin_boost, 2),
            "rel_strength":  round(_rs_pts, 2),
            "persist":       round(float(m.get("persist_bonus") or 0.0), 2),
            "cell":          round(float(m.get("cell_pts") or 0.0), 2),
            "mtf_trigger":   round(float((m.get("mtf") or {}).get("boost_pts") or 0.0), 2),
        }
        
        # ── OTONOM GÖLGE ARENA ENJEKSİYONU (Canlı Paper Trading - Gerçek Para Disiplini) ──
        # Eğer liyakat süzgecinden başarıyla geçmiş ve yüksek skor almışsa, Gölge Arena'ya otonom test için at!
        if ranking_score >= 70.0 and m.get("is_market_open") and m.get("decision_gate") == "ALLOW_ENTRY":
            clean_sym_upper = sym.upper().replace("BINANCE:", "").replace("CRYPTO:", "")
            # 1. Endeks ve Göstergeleri Engelle (VIX, QQQ, SPY, DXY vb. asla hisse gibi alınamaz!)
            if clean_sym_upper in NON_TRADABLE_BENCHMARKS:
                pass
            # 2. 120 Dakikalık Dinlenme Karantinası Kontrolü
            elif hasattr(live_trade_manager, "shadow_cooldown") and live_trade_manager.shadow_cooldown.get(clean_sym_upper, 0) > time.time():
                pass
            else:
                is_already_open = any(p.symbol.upper() == sym.upper() and "CLOSED" not in p.status for p in live_trade_manager.shadow_positions.values()) or any(p.symbol.upper() == sym.upper() and p.status == "OPEN" for p in live_trade_manager.positions.values())
                crypto_open = sum(1 for p in live_trade_manager.shadow_positions.values() if p.market == "CRYPTO" and "CLOSED" not in p.status)
                nasdaq_open = sum(1 for p in live_trade_manager.shadow_positions.values() if p.market in ("NASDAQ", "US_STOCK", "STOCK") and "CLOSED" not in p.status)
                bist_open = sum(1 for p in live_trade_manager.shadow_positions.values() if p.market == "BIST" and "CLOSED" not in p.status)
                total_open = crypto_open + nasdaq_open + bist_open
                
                # TSİ 02:00 - 05:00 Gece Kilidi (Asya Açılışı Altcoin Likidasyon Şoku Kalkanı)
                from datetime import datetime, timezone
                now_trt_hour = (datetime.now(timezone.utc).hour + 3) % 24
                now_trt_min = datetime.now(timezone.utc).minute
                is_crypto_night_locked = (market == "CRYPTO" and (2 <= now_trt_hour < 5) and clean_sym_upper not in ("BTCUSDT", "ETHUSDT", "BTC", "ETH"))

                # KOTA DİSİPLİNİ: Max 4 Kripto, Max 4 NASDAQ, Max 2 BIST (Toplam Max 10 Elit Varlık)
                market_quota_available = (
                    (market == "CRYPTO" and crypto_open < SHADOW_QUOTA["CRYPTO"] and not is_crypto_night_locked) or
                    (market in ("NASDAQ", "US_STOCK", "STOCK") and nasdaq_open < SHADOW_QUOTA["NASDAQ"]) or
                    (market == "BIST" and bist_open < SHADOW_QUOTA["BIST"])
                )

                # ASLA TEPEDEN / İĞNEDEN ALIM YOK: FOMO, Geç Kalınmışlık, Aşırı Tepeye Yakınlık veya Tuzak Filtresi
                try:
                    from services.engine.macro_event_radar import macro_event_radar as _mer
                    _radar_block = bool(_mer.get_defense().get("block_new_entries"))   # haber şoku: yeni giriş yok
                except Exception:
                    _radar_block = False
                try:
                    _mh_open = bool(market_hours_validator.is_market_open(sym)[0])
                except Exception:
                    _mh_open = True
                is_pure_candidate = (
                    tier >= 2 and
                    not m.get("is_late_fomo", False) and
                    m.get("peak_drawdown_pct", 0.0) <= 1.2 and
                    m.get("momentum_phase") in ("COILED_SPRING", "EARLY_EXPLOSION", "ACCUMULATION", "RELATIVE_STRENGTH")
                )
                
                # [R10] KAYIP KORUMASI (Darwinist): rejim beklentisine göre giriş kapısı, art arda kaybeden sembolde artan
                # karantina ve 'beklenen hareket > 3x işlem maliyeti' şartı. Keşif korunur: VCP/füze + yüksek skor girer.
                try:
                    from services.engine import loss_guard as _lg
                    from services.engine.shadow_archive_engine import shadow_archive_engine as _sa
                    _rows = _sa.archive_history
                    _pol = _lg.policy_now(_rows)
                    _open_here = crypto_open if market == "CRYPTO" else (nasdaq_open if market in ("NASDAQ", "US_STOCK", "STOCK") else bist_open)
                    try:
                        from services.engine.market_sniffer import market_sniffer as _ms
                        _adv = _ms.advice(market)
                    except Exception:
                        _adv = {"probe_only": False, "edge": {}, "context": {}}
                    # Rejim VEYA seans/rejim bağlamı kanıtlı biçimde zararlıysa PROBE (düşük maruziyetle keşif sürer)
                    _probe = (_pol.get("mode") == "PROBE") or bool(_adv.get("probe_only"))
                    _eff = _lg.PROBE if _probe else _lg.NORMAL
                    _lg_ok = _lg.may_enter(_eff, int(tier), float(ranking_score), _open_here)
                    _lg_cool = _lg.loss_streak_cooldown(sym, _rows)
                    _edge_ok = float(m.get("runway_pct") or 0.0) >= 3.0 * _lg.round_trip_cost_pct(market)
                except Exception as _lge:
                    logger.debug(f"[LOSS GUARD] atlandı: {_lge}")
                    _lg_ok, _lg_cool, _edge_ok, _pol, _probe, _adv = True, 0.0, True, {}, False, {}
                m["loss_guard"] = {"mode": "PROBE" if _probe else _pol.get("mode"), "why": _pol.get("why"), "cooldown_s": round(_lg_cool),
                                   "edge_ok": _edge_ok, "context_edge": (_adv.get("edge") or {}).get("avg_net")}

                can_open = (
                    not _radar_block and
                    _mh_open and
                    not is_already_open and
                    total_open < SHADOW_TOTAL_MAX and
                    market_quota_available and
                    is_pure_candidate and
                    _lg_ok and _lg_cool <= 0 and _edge_ok
                )
                
                if can_open:
                    import uuid
                    from services.market_feed.live_stream import ActivePosition
                    # [R5] eski `continue` bu varlığın kalan alanlarını (confidence_label vb.) atlıyordu; seans kontrolü can_open'a taşındı.
                    # Dinamik Güvenli SL & TP (Kripto için %1.8-%2.4 SL / %3.5-%5.5 TP; Hisse için %2.0-%2.8 SL / %4.5-%6.5 TP)
                    if market == "CRYPTO":
                        calc_atr = max(1.2, min(2.4, m.get("atr_pct") or 1.8))
                        dyn_sl_pct = min(2.40, max(1.80, calc_atr * 1.1))
                        dyn_tp_pct = max(3.50, dyn_sl_pct * 1.60)
                    else:
                        calc_atr = max(1.8, min(3.5, m.get("atr_pct") or 2.2))
                        dyn_sl_pct = min(2.80, max(2.00, calc_atr * 1.1))
                        dyn_tp_pct = max(4.50, dyn_sl_pct * 1.80)

                    tp_price = round(price * (1 + (dyn_tp_pct / 100.0)), 8)
                    sl_price = round(price * (1 - (dyn_sl_pct / 100.0)), 8)
                    pos_id = f"SHADOW_{sym}_{uuid.uuid4().hex[:4].upper()}"
                    
                    new_shadow_pos = ActivePosition(
                        id=pos_id,
                        symbol=sym,
                        market=market,
                        side="BUY",
                        entry_price=price,
                        current_price=price,
                        quantity=round(100.0 / price, 6) if price > 0 else 0,
                        nominal_value=100.0,
                        target_profit_price=tp_price,
                        stop_loss_price=sl_price,
                        break_even_trigger_price=round(price * (1 + ((dyn_sl_pct * 0.75) / 100.0)), 8),
                        opened_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                        status="SHADOW_OPEN",
                        confidence_score=ranking_score,
                        entry_indicators={"ctx": _ctx_tag(), "score": ranking_score, "market_regime": "DİNAMİK YARIŞ SÜZGECİ", "badge": m.get("badge", ""), "max_holding_hours": 2.5, "max_holding_minutes": 150, "tier": tier, "phase": m.get("momentum_phase")}
                    )
                    live_trade_manager.shadow_positions[pos_id] = new_shadow_pos
                    
                    # Aktif pozisyonları anında diske yedekle
                    try:
                        from services.engine.shadow_archive_engine import shadow_archive_engine
                        shadow_archive_engine.save_active_positions(live_trade_manager.shadow_positions)
                    except Exception:
                        pass

                    try:
                        from services.engine.bot_thought_stream import bot_thought_stream
                        bot_thought_stream.add_throttled(
                            category="⚔️ GÖLGE ARENA", 
                            symbol=sym, 
                            message=f"Skor %{ranking_score:.1f} ({m.get('badge', 'LİYAKAT')}) ile Gölge İşlem Açıldı! [Hedef: ${tp_price:.4f} (+%{dyn_tp_pct:.1f}) | Stop: ${sl_price:.4f} (-%{dyn_sl_pct:.1f}) | 2.5 Saatlik (150 Dk) Dinamik Rotasyon]", 
                            level="SUCCESS", 
                            cooldown_sec=300
                        )
                    except Exception:
                        pass

        m["confidence_label"] = (
            "DATA_BLOCKED" if m.get("decision_gate") != "ALLOW_ENTRY" else
            "HIGH_EVIDENCE" if m["indicator_coverage"] >= 0.83 and historical_sample >= 20
            else "LIVE_TECHNICAL" if m["indicator_coverage"] >= 0.83
            else "PARTIAL_DATA"
        )
        m["historical_sample"] = historical_sample

    # --- REVERSAL ENGINE (DİP AVCISI) KUTULARI (Düşen Bıçaklar Yalnızca Kill-Switch Modunda) ---
    try:
        from services.risk_engine.reversal_engine import reversal_engine
        for rev_sym in reversal_engine.target_symbols:
            raw_sym = rev_sym.split(":")[-1] if ":" in rev_sym else rev_sym
            rev_data = live_data.get(raw_sym, {})
            # Veri eksikse anahtar None gelebiliyor (.get varsayılanı devreye girmez) -> None>=float hatası tüm döngüyü düşürüyordu.
            rev_price = float(rev_data.get("price") or 0.0)
            rev_rsi = float(rev_data.get("rsi") or 0.0)
            rev_vol = float(rev_data.get("volume_ratio") or 0.0)
            rev_chg = float(rev_data.get("change_pct") or 0.0)
            if rev_price <= 0:
                continue  # fiyatı olmayan sembol için sahte 'dip' kutusu üretme
            
            # Gerçekçi Güven Skoru & Durum Mesajı:
            if rev_chg < 0:
                realistic_conf = max(15.0, min(35.0, 50.0 - (rev_rsi * 0.8)))
                if rev_vol >= 1.8:
                    rev_status = "🩸 SERT DÜŞÜŞ (Yüksek Satış Hacmi - Bıçak Tutulmaz!)"
                elif rev_rsi <= 30:
                    rev_status = "🩸 Kanama Sürüyor (Dip Henüz Oturmadı)"
                else:
                    rev_status = "⚠️ Düşüş Trendi (İzleme Modu - Alım Yok)"
            else:
                realistic_conf = max(30.0, min(52.0, 45.0 + (rev_vol * 2.0)))
                rev_status = "⚡ Hacimli Tepki Teyidi (Dipten Uyanış)"

            if reversal_engine.is_active:
                rev_status = "🔮 Otonom İnfaz Devrede (Kill-Switch Tetiklendi!)"
            
            rev_market = "CRYPTO"
            rev_open = True
            if "BIST:" in rev_sym:
                rev_market = "BIST"
                rev_open = is_bist_open if 'is_bist_open' in locals() else True
            elif "NASDAQ:" in rev_sym:
                rev_market = "NASDAQ"
                rev_open = is_nasdaq_open if 'is_nasdaq_open' in locals() else True

            matrix_results.append({
                "symbol": raw_sym,
                "market": rev_market,
                "is_market_open": rev_open,
                "price": rev_price,
                "change_pct": rev_chg,
                "rsi": rev_rsi,
                "volume_ratio": rev_vol,
                "decision": "BLOCK" if rev_chg < 0 else "WAIT",
                "badge": "🔮 DİP AVCISI",
                "reason": rev_status,
                "is_reversal": True,
                # Açık kapı: düşen/veri-doğrulanmamış dip kaydı varsayılan 'ALLOW_ENTRY' ile podyum-uygun sayılmasın (yalnız kill-switch + pozitif tepki).
                "decision_gate": "ALLOW_ENTRY" if (rev_chg >= 0 and reversal_engine.is_active) else "BLOCKED",
                "tier": 2 if (rev_chg >= 0 and reversal_engine.is_active) else 0,
                "score": 0,
                "momentum_phase": "PANIC_DUMP" if rev_chg < 0 else "REVERSAL_MONITOR",
                "confidence_score": round(realistic_conf, 1),
                "indicator_coverage": 1.0
            })
    except Exception as e:
        print("Reversal Engine Entegrasyon Hatası:", e)

    # KOVALAMA FİLTRESİ (17 Eki konseyi; GÖZLEM modunda, bkz. chase_filter.ENFORCE): kesitte son 1 saatin en güçlü %20'si işaretlenir.
    # Kanıt: 174 gün x 83 kripto, 3 sa göreli getiri iki rejimde de negatif (BTC7g yukarı -0.05 t-3.0 / aşağı -0.03 t-2.0); podyum
    # ve ilk-4 tam bu kümeyi seçiyordu. Büyüklük maliyetin onda biri: kâr kuralı DEĞİL, kayıp azaltıcı.
    try:
        from services.engine import chase_filter as _cf
        _cf.apply([m for m in matrix_results if m.get("market") == "CRYPTO" and not m.get("is_reversal")])
    except Exception as _cfe:
        print("Kovalama filtresi hatası:", _cfe)

    # REJİME DUYARLI KOVALAMA KAPISI v2 (4 Ara, Darwin Ar-Ge + konsey): MEGA_BULL'da RSI>55 / geç (late_override) adaylar podyumdan
    # çıkar (30 dk rejim kilidi + RSI histerezisi); diğer rejimlerde ve 24s/geniş-geç bileşenlerinde yalnız işaretlenir.
    try:
        from services.engine import regime_chase_gate as _rcg
        _rc_n = _rcg.apply([m for m in matrix_results if m.get("market") == "CRYPTO" and not m.get("is_reversal")])
        if _rc_n and time.time() - globals().get("_RCG_LOG_TS", 0.0) > 300:
            globals()["_RCG_LOG_TS"] = time.time()
            print("Rejim kovalama kapısı:", _rcg.stats())
    except Exception as _rcge:
        print("Rejim kovalama kapısı hatası:", _rcge)

    # DAVRANIŞ ATLASI + OLASILIK ALANI (Darwin SS birimi): günde bir arka planda kurulur; her kripto satıra varlığın bu rejimdeki
    # sonuç dağılımı (TP önce / SL önce / zaman aşımı) ve 'yapmadığı' hükmü eklenir. Zorlama (podyumdan eleme) yalnız
    # kanıtlı rejimde (behavior_atlas.VETO_REGIMES = AŞAĞI; ileriye-yürüyen sınama 180 gün); diğer rejimde gözlem + kayıt.
    try:
        from services.engine import behavior_atlas as _BA
        _crows = [m for m in matrix_results if m.get("market") == "CRYPTO" and not m.get("is_reversal") and m.get("symbol")]
        _real_syms = [p.symbol for p in live_trade_manager.positions.values() if getattr(p, "market", "") == "CRYPTO"]
        _BA.behavior_atlas.maybe_refresh([m["symbol"] for m in _crows] + _real_syms)
        for m in _crows:
            _pf = _BA.behavior_atlas.field(m["symbol"])
            if not _pf:
                continue
            m["pfield"] = {k: _pf[k] for k in ("state", "p_tp_first", "breakeven", "p_below_be", "n", "regime", "dist", "veto")}
            if _BA.enforced(_pf) and m.get("podium_eligible"):
                m["podium_eligible"] = False
                if m.get("flash_priority"):
                    m["flash_priority"] = False        # veto flash önceliğini de bağlar (eskiden sıralama bayrağı ilk anahtardı ve veto delinirdi)
                    m["flash_vetoed"] = True
                    m.pop("flash_override", None)
                m["reason"] = (f"🐈 OLASILIK ALANI: bu varlık {_pf['regime']} rejiminde bunu yapmıyor (TP önce %{_pf['p_tp_first'] * 100:.0f} < "
                               f"başabaş %{_pf['breakeven'] * 100:.0f}, n={_pf['n']}) | " + str(m.get("reason") or ""))
    except Exception as _bae:
        print("Davranış atlası hatası:", _bae)

    # Varlıkları market bazında ayır
    crypto_all = [m for m in matrix_results if m["market"] == "CRYPTO"]
    bist_all = [m for m in matrix_results if m["market"] == "BIST"]
    nasdaq_all = [m for m in matrix_results if m["market"] == "NASDAQ"]

    # +2 HİSTEREZİSLİ VE STABİL SIRALAMA (Kartların Takla Atmasını ve Titremesini Bitirir)
    crypto_normal = _hysteresis_sort([m for m in crypto_all if not m.get("is_reversal")], "CRYPTO")
    crypto_reversal = sorted([m for m in crypto_all if m.get("is_reversal")], key=lambda x: x.get("confidence_score", 0), reverse=True)
    # Reversal sadece kill-switch tetiklendiğinde ve en sonda eklenir; momentum ilk 10'una KESİNLİKLE sokulmaz!
    final_crypto = (crypto_normal + crypto_reversal) if reversal_engine.is_active else crypto_normal

    bist_normal = _hysteresis_sort([m for m in bist_all if not m.get("is_reversal")], "BIST")
    final_bist = bist_normal

    nasdaq_normal = _hysteresis_sort([m for m in nasdaq_all if not m.get("is_reversal")], "NASDAQ")
    # SEANS DIŞI DONDURMA: seans öncesi/sonrası hacim oranı VARSAYIMSAL tabana bölünür (8x'e kadar şişer) ve sıralamayı bozuyordu.
    # PRE/POST/CLOSED'da tahta son düzenli seans sırasında kalır, satırlar 'SEANS ÖNCESİ' vb. etiketlenir (services/engine/session_freeze.py).
    try:
        from services.engine import session_freeze as _sf
        from services.risk_engine.market_hours import get_us_session as _gus
        import datetime as _dtm
        nasdaq_normal = _sf.apply(nasdaq_normal, _gus(_dtm.datetime.now(_dtm.timezone.utc)).get("session", "CLOSED"))
        if nasdaq_normal and nasdaq_normal[0].get("rank_frozen"):
            # açılışta histerezis seans öncesi sırayı değil dondurulmuş sırayı 'önceki sıra' saysın
            _last_rankings["NASDAQ"] = {it["symbol"]: idx + 1 for idx, it in enumerate(nasdaq_normal)}
    except Exception as _sfe:
        print("Seans dondurma hatası:", _sfe)
    final_nasdaq = nasdaq_normal

    # HAREKET RADARI: ilk-22 dışında kalıp hacimle sıçrayan varlık (METIS vakası) listede dürüst etiketle görünür; kapılar değişmez.
    try:
        from services.engine import surge_radar as _sr
        for _lst0 in (final_crypto, final_nasdaq):
            for _i0, _it0 in enumerate(_lst0):
                _it0["rank_index"] = _i0 + 1
        _crypto_view = _sr.select(final_crypto, 22)
        _nasdaq_view = _sr.select(final_nasdaq, 22)
        _sr.notify(final_crypto + final_nasdaq)
    except Exception as _sre:
        print("Hareket radarı hatası:", _sre)
        _crypto_view, _nasdaq_view = final_crypto[:22], final_nasdaq[:22]
    grouped_matrix = {
        "CRYPTO": _crypto_view,
        "BIST": final_bist[:12],
        "NASDAQ": _nasdaq_view
    }
    
    # ── [R5] RANK KÖPRÜSÜ: router sıralaması -> Darwin Arena / Turnuva (tek kaynak) ──
    try:
        from services.engine import rank_bridge
        for _lst in (final_crypto, final_bist, final_nasdaq):
            for _i, _it in enumerate(_lst):
                _it["rank_index"] = _i + 1
        try:
            from services.engine.persistence import persistence as _pers2
            for _it in matrix_results:
                if _it.get("is_reversal") or not _it.get("symbol"):
                    continue
                _pers2.note_rank(_it["symbol"], int(_it.get("rank_index") or 9999))
                _ps = _pers2.state(_it["symbol"])
                _it["rank_delta"], _it["entry_ready"] = _ps["rank_delta"], bool(_ps["entry_ready"] and _it.get("podium_eligible"))
        except Exception:
            pass
        # FLASH YARIŞI: ortak flash tanımı (services/engine/flash_lane) -> satır bayrağı (DYL rozeti, gölge arena yuvası) + şerit + admin önerisi
        try:
            from services.engine.flash_lane import flash_lane as _fl_, is_flash_row as _isf_
            for _fit in matrix_results:
                _fit["is_flash"] = bool(_isf_(_fit))
            _fl_.update(matrix_results)
        except Exception as _fe:
            print("Flash şeridi hatası:", _fe)
        rank_bridge.publish(matrix_results)
        # FIRSAT OLGUNLAŞMA HATTI: DYL ile AYNI satırlar -> aşama (izlemede/olgunlaşıyor/ramak kala/hazır) + eksik koşul; akışa yalnız değişim
        try:
            from services.engine.opportunity_pipeline import opportunity_pipeline as _op
            _radar = {}
            try:
                from services.engine.runway_lab import runway_radar as _rwr
                _radar = {c_["sym"]: c_["score"] for c_ in (_rwr.data.get("candidates") or []) if c_.get("sym")}
            except Exception:
                _radar = {}
            _op.update(matrix_results, radar=_radar)
        except Exception as _ope:
            print("Fırsat hattı hatası:", _ope)
        try:
            from services.engine.thesis_ledger import thesis_ledger as _tl_
            from services.market_feed.live_stream import live_trade_manager as _ltm_
            _tl_.observe(matrix_results, positions=_ltm_.positions, history=_ltm_.trade_history[:300])   # tez defteri: koşul bozulması (yalnız ölçer)
        except Exception:
            pass
        try:
            from services.engine.board_recorder import board_recorder as _br_
            _br_.maybe_record(matrix_results)           # etiketleme raporu için tahta anlık görüntüsü (5 dk'da bir, jsonl)
        except Exception:
            pass
    except Exception as _e:
        print("Rank köprüsü hatası:", _e)

    # ── DARWİNİAN PODYUM (İLK 4 YARIŞ ADAYI) BİRİKİM, ANALİZ VE EVRİM TAKİBİ ──
    # Kullanıcı Direktifi: "ilk 4 varlık kutucugunu biriktirerek dogrumu başarılı analiz etmişmiyim yarıştırmışmıyım darwinz yarıştırarak oluşan geçmiş bilgilerde esneterek yapılandırmalıyız"
    try:
        from services.engine.darwin_podium_tracker import darwin_podium_tracker
        from services.engine import fair_rank as _fr2
        # [R5-F5] Yalnızca podyum-uygun (tier>=2, kapı açık, geç kalınmamış) adaylar 'seçim' sayılır.
        darwin_podium_tracker.record_podium_snapshot("CRYPTO", _fr2.podium(final_crypto, 4), live_data)
        darwin_podium_tracker.record_podium_snapshot("BIST", _fr2.podium(final_bist, 4), live_data)
        darwin_podium_tracker.record_podium_snapshot("NASDAQ", _fr2.podium(final_nasdaq, 4), live_data)
    except Exception:
        pass

    # ── BOT DÜŞÜNCE AKIŞI (CANLI KRİPTO FIRSAT BESLEMESİ) ──
    # Eskiden ilk 8 kripto her 90 sn'de tahtadaki gerekçenin AYNISIYLA akışa yazılıyordu (kutucuğun kopyası, 'düşünce' değil).
    # Artık yalnız DURUM DEĞİŞİMİ yazılır: faz/rütbe/giriş-hazır değişti mi? İlk görülen varlık yalnız rütbe>=2 ise yazılır.
    try:
        from services.engine.bot_thought_stream import bot_thought_stream
        # Darwin duruşu (strateji turnuvası): NAKİT derken yeşil 'Aday / Onay' basmak çelişkidir (ileri turnuva: NAKİT kovalarında tüm varyantlar en kötü)
        try:
            from services.engine.strategy_tournament import current_cached as _stc
            _stance = str((_stc() or {}).get("stance") or "")
        except Exception:
            _stance = ""
        for rank_idx, c in enumerate(final_crypto[:8]):
            c_sym = c.get("symbol", "")
            if not c_sym:
                continue
            c_tier = int(c.get("tier", 1) or 1)
            c_phase = c.get("momentum_phase", "?")
            c_ready = bool(c.get("entry_ready"))
            prev = _thought_last_state.get(c_sym)
            cur = (c_phase, c_tier, c_ready)
            _thought_last_state[c_sym] = cur
            if prev == cur or (prev is None and c_tier < 2):
                continue
            c_conf = float(c.get("confidence_score", 0.0) or 0.0)
            c_chg = float(c.get("change_pct", 0.0) or 0.0)
            c_vol = c.get("volume_ratio")
            c_cmf = c.get("cmf")
            facts = f"Güven %{c_conf:.1f} | gün %{c_chg:+.2f} | hacim {('%.1fx' % c_vol) if c_vol is not None else '-'} | CMF {('%+.2f' % c_cmf) if c_cmf is not None else '-'}"
            if prev is None:
                head = f"#{rank_idx + 1} sıraya yarış adayı olarak girdi ({c_phase}, rütbe {c_tier})."
            else:
                head = f"#{rank_idx + 1}: {prev[0]} (rütbe {prev[1]}) → {c_phase} (rütbe {c_tier})" + (" — giriş-hazır" if c_ready and not prev[2] else "") + "."
            # 'Aday / Onay' (SUCCESS) yalnız GERÇEKTEN podyuma uygun (olasılık alanı vetosu sonrası) ve Darwin NAKİT demiyorken.
            # Eskiden rütbe>=2 her satır yeşil kart oluyordu; aynı kartta 'OLASILIK ALANI: bunu yapmıyor' yazıyordu (çelişki).
            _ok_pod = bool(c.get("podium_eligible")) and not c.get("is_late_fomo")
            _veto = bool((c.get("pfield") or {}).get("veto"))
            if _stance:
                facts += f" | Darwin duruşu: {_stance}"
            if c_tier >= 2 and not _ok_pod:
                head += " Podyum dışı" + (" (olasılık alanı vetosu)" if _veto else "") + "."
            if c_tier >= 2 and _ok_pod and _stance == "NAKİT":
                head += " Darwin NAKİT diyor: bu duruşta seçimler ileri turnuvada en kötü."
            _lvl = ("SUCCESS" if (c_tier >= 2 and _ok_pod and _stance != "NAKİT") else
                    "INFO" if c_tier >= 1 else "WARNING")
            bot_thought_stream.add_throttled(
                category=c.get("badge", "KRİPTO"), symbol=c_sym,
                message=f"{head} {c.get('reason', '')} [{facts}]",
                level=_lvl, cooldown_sec=90)
    except Exception:
        pass

    # === GLOBAL MACRO FORESIGHT (SESLİ ÖNSEZİ) ===
    now_ts = time.time()
    for m_name, assets in grouped_matrix.items():
        if not assets: continue
        
        # Sadece 30 dakikada bir aynı anonsu tekrarla
        if now_ts - _macro_voice_state.get(m_name, {}).get("last_spoken", 0) < 1800:
            continue
            
        # [R6] eksik (None) alan varsayılanla doldurulmaz: o varlık ilgili istatistiğe katılmaz
        high_vol_dumps = [a for a in assets[:20] if a.get("rsi") is not None and a.get("volume_ratio") is not None and a["rsi"] < 35 and a["volume_ratio"] > 1.2]
        high_vol_pumps = [a for a in assets[:20] if a.get("rsi") is not None and a.get("volume_ratio") is not None and a["rsi"] > 65 and a["volume_ratio"] > 1.2]
        low_vol_stagnant = [a for a in assets[:20] if a.get("volume_ratio") is not None and a["volume_ratio"] < 0.75]
        
        active_pos_count = len([p for p in live_trade_manager.positions.values() if p.status == "OPEN"])
        
        import random
        
        if len(high_vol_dumps) >= 5:
            _macro_voice_state[m_name] = {"last_spoken": now_ts}
            msg = random.choice([
                f"Dikkat komutan. {m_name} cephesinde sert bir çöküş paniği var. Nakitte beklemek en iyisi.",
                f"{m_name} piyasasında kan gövdeyi götürüyor. Balinalar satışa geçti, kalkanları kaldır.",
                f"Acil durum. {m_name} tarafında hacimli satışlar başladı, radarı izlemeye al."
            ])
            threading.Thread(target=speak_turkish, args=(msg,)).start()
        elif len(high_vol_pumps) >= 5:
            _macro_voice_state[m_name] = {"last_spoken": now_ts}
            msg = random.choice([
                f"Mükemmel haber. {m_name} tarafında mega boğa piyasası tetiklendi. Hacimler patlıyor.",
                f"{m_name} cephesinde roketler ateşlendi. Piyasaya devasa para girişi var.",
                f"Komutan, {m_name} piyasasında rüzgar arkamızda. Fırsatları değerlendirme zamanı."
            ])
            threading.Thread(target=speak_turkish, args=(msg,)).start()
        elif len(low_vol_stagnant) >= 10:
            _macro_voice_state[m_name] = {"last_spoken": now_ts}
            msg = random.choice([
                f"{m_name} piyasasında hacim tamamen kurumuş durumda. Fırsat yok, beklemede kalıyoruz.",
                f"{m_name} tarafında yaprak kıpırdamıyor. Enerjimizi boşa harcamayalım.",
                f"Sessizlik hakim. {m_name} cephesinde sığ sular, işlem yapmak için tehlikeli."
            ])
            threading.Thread(target=speak_turkish, args=(msg,)).start()
        elif active_pos_count >= 14 and m_name == "CRYPTO": # Sadece bir kere söylemesi için CRYPTO sekmesinde tetiklensin
            _macro_voice_state[m_name] = {"last_spoken": now_ts}
            msg = random.choice([
                f"Kasa kapasitesi doldu. İçeride çok fazla açık pozisyon var. Yeni alımlar durduruldu.",
                f"Komutan, maksimum portföy limitine ulaştık. Nakit koruma protokolü devrede.",
                f"Tüm slotlar dolu. Şuan sadece mevcut pozisyonları koruma ve devasa fırsatları izleme modundayız."
            ])
            threading.Thread(target=speak_turkish, args=(msg,)).start()

    result = {
        "status": "success",
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S UTC"),
        "markets_overview": overview,
        "total_monitored_assets": len(matrix_results),
        "signals_summary": {
            "BUY":  len([m for m in matrix_results if m["decision"] == "BUY"]),
            "SELL": len([m for m in matrix_results if m["decision"] == "SELL"]),
            "WAIT": len([m for m in matrix_results if m["decision"] == "WAIT"]),
            "HOLD": len([m for m in matrix_results if m["decision"] == "HOLD"])
        },
        "grouped": grouped_matrix,
        "matrix": matrix_results
    }
    # Küresel olay/makro savunma seviyesi (şu an yalnız gölge arena GİRİŞİNİ durdurur; sıralama puanına bağlı DEĞİL — panelde açıkça gösterilir)
    try:
        from services.engine.macro_event_radar import macro_event_radar as _mer2
        _df = _mer2.get_defense()
        result["macro_defense"] = {"level": int(_df.get("level", 0)), "block_new_entries": bool(_df.get("block_new_entries")),
                                   "reasons": list(_df.get("reasons") or [])[:2]}
    except Exception:
        pass
    # Son 2 saatin en çok yükselenleri + elenme nedenleri + kapı bazlı kanıt (hata panoyu düşürmez)
    try:
        from services.engine.missed_risers import missed_risers as _mr
        result["missed_risers"] = _mr.update(matrix_results)
    except Exception as _e_mr:
        logger.warning(f"[KAÇIRILAN YÜKSELENLER] güncellenemedi: {_e_mr}")
    # Cache'e kaydet
    _matrix_cache["data"] = result
    _matrix_cache["ts"] = time.time()
    return result


@router.get("/market-index/three-way")
async def get_three_way_market_index():
    """
    3-Way Endeksli Piyasa Penceresi (NASDAQ, BIST, KRİPTO) canlı veri taraması
    """
    live_data = await asyncio.to_thread(tradingview_live_client.fetch_live_market_data)
    
    nasdaq_list = []
    bist_list = []
    crypto_list = []
    
    for sym, item in live_data.items():
        mkt = item.get("market", "UNKNOWN")
        is_open, msg, _ = market_hours_validator.is_market_open(sym)
        payload = {**item, "is_market_open": is_open, "market_status": msg}
        
        if mkt == "NASDAQ":
            nasdaq_list.append(payload)
        elif mkt == "BIST":
            bist_list.append(payload)
        elif mkt == "CRYPTO":
            crypto_list.append(payload)
            
    return {
        "status": "success",
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S UTC"),
        "markets": {
            "NASDAQ": {
                "count": len(nasdaq_list),
                "is_open": market_hours_validator.is_market_open("NVDA")[0],
                "items": nasdaq_list
            },
            "BIST": {
                "count": len(bist_list),
                "is_open": market_hours_validator.is_market_open("THYAO")[0],
                "items": bist_list
            },
            "CRYPTO": {
                "count": len(crypto_list),
                "is_open": True,
                "items": crypto_list
            }
        }
    }

@router.get("/live-feed")
async def get_live_market_feed():
    """
    Canlı Borsa Hisse İniş Çıkışları ve Anlık Dalgalanma Akışı
    """
    return live_trade_manager.get_live_prices()

from services.data_ingestion.news_macro_feed import news_macro_feed
@router.get("/news")
async def get_live_news():
    return news_macro_feed.fetch_live_news()
