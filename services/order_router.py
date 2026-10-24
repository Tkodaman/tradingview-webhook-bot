"""
Emir Yönlendirici (Order Router)

Webhook (TradingView) ve otonom motor (auto_runner) sinyallerini sert risk motoruna, konseye ve
broker köprülerine iletir.

Bu sürümde giderilen başlıca mantık hataları (ayrıntı: docs/REVIZYON_RAPORU.md):
  1. `process_order` içindeki yerel `import` satırları `live_trade_manager`, `get_broker`, `datetime`...
     adlarını TÜM fonksiyon boyunca yerel yapıyordu -> micro-sync, portföy kotası ve kopya-alım koruması
     UnboundLocalError ile SESSİZCE devre dışıydı. Artık modül düzeyi importlar kullanılır.
  2. ÇIKIŞ (SELL/CLOSE) sinyalleri konsey, spread, FOMO, piyasa saati, bayat-veri ve risk kapılarından geçip
     engellenebiliyordu. Artık çıkışlar hızlı yoldan, her zaman uygulanır.
  3. Üç ayrı TP/SL hattı (router, dinamik ATR, pozisyon yöneticisi) birbirini bozuyor, net R:R çoğu işlemde
     1'in altına düşüyordu; broker emri ise yerel pozisyondan farklı seviyelerle gönderiliyordu.
     Artık TEK hat: seviyeler hesaplanır -> net R:R doğrulanır -> pozisyon yöneticisi nihai seviyeleri üretir
     -> broker emri tam bu nihai seviyelerle gider.
  4. Risk motorunun pozisyon küçültmesi (RULE_POSITION_DOWNSCALE_*) hiçbir yerde uygulanmıyordu.
  5. Kripto ve hisse bütçeleri/özkaynakları gerçekten ayrı hesaplanır (eskiden Alpaca özkaynağı kriptoda da kullanılıyordu).
  6. Paper/Live kararı tek yerden (settings.paper_for) çözülür; alım ve satım aynı hesaba gider.
"""
from schemas.webhook import WebhookSignal
from core.config import settings
from core.logger import logger
from core.markets import (
    classify_market, is_major_crypto, get_profile, spread_limit_for, net_rr, normalize_symbol,
)
from services.analyzer.agent import analyzer_agent
from services.market_feed.live_stream import live_trade_manager
from services.broker.factory import get_broker
from services.agent_consensus.council import council_engine
from services.risk_engine.market_hours import market_hours_validator
from typing import Dict, Any, Optional, Tuple, List
from datetime import datetime, timezone, timedelta
import json
import os
import re
import random
import threading
import time

# --- FREQTRADE COOLDOWN GUARD ---
# Bir işlem kapatıldığında (SELL/CLOSE), aynı coin'e hemen (örn. 10 dakika) geri girilmesini engeller.
_freqtrade_cooldowns: Dict[str, float] = {}
_orphan_close_ts: Dict[str, float] = {}
FREQTRADE_COOLDOWN_SEC = 600

ENTRY_ACTIONS = ("BUY", "LONG")
EXIT_ACTIONS = ("SELL", "CLOSE", "FLAT")

# Gece kilidinde BTC/ETH majörleri hacim teyidiyle serbesttir (altcoinler değil).
from services.risk_engine.session_guards import NIGHT_LOCK_MAJORS  # noqa: F401  (tek kaynak; geriye uyumluluk için ad korunur)

# Minimum NET ödül/risk: bunun altı maliyetler sonrası beklenen değeri negatif yapar.
HARD_FLOOR_NET_RR = 1.0

_QUOTE_SUFFIXES = ("USDT", "USDC", "FDUSD", "BUSD", "TUSD", "TRY", "USD")


# ---------------------------------------------------------------------------
# Yardımcılar
# ---------------------------------------------------------------------------
def _thought(category: str, symbol: str, message: str, level: str = "WARNING", cooldown_sec: int = 120):
    """Düşünce akışına yaz. (Eski kod olmayan `utils.thought_stream` modülünü içe aktarıyordu ->
    bu bildirimler sessizce kayboluyordu.)"""
    try:
        from services.engine.bot_thought_stream import bot_thought_stream
        bot_thought_stream.add_throttled(category, symbol, message, level, cooldown_sec=cooldown_sec)
    except Exception:
        pass


def _canon(symbol: str) -> str:
    """Pozisyon sembolü karşılaştırması için tek biçim (open_position BATUSD -> BATUSDT yapar)."""
    try:
        s = normalize_symbol(symbol)
    except ValueError:
        s = str(symbol).upper()
    if s.endswith("USD") and len(s) > 3:
        s += "T"
    if classify_market(s) == "CRYPTO":
        # Kripto: BTCUSDT / BTCTRY / BTC_TRY AYNI varlıktır (Binance TR'de hepsi BTC_TRY çiftine gider).
        # Çift pozisyon, cooldown ve zarar-kesici karantinasının kuote değiştirerek aşılmasını önler.
        return "C:" + _base_asset(s)
    return s


def _pos_symbol(symbol: str) -> str:
    """Pozisyon yöneticisinin kullandığı sembol biçimi (kripto -> TABANUSDT), devre kesici anahtarı için."""
    try:
        s = normalize_symbol(symbol)
    except ValueError:
        s = str(symbol).upper()
    if classify_market(s) == "CRYPTO":
        return _base_asset(s) + "USDT"
    return s


def _base_asset(symbol: str) -> str:
    """Broker sembolleri farklı biçimdedir (BTC_TRY, BTCUSDT, BTC/USD). Taban varlığı çıkarır."""
    s = str(symbol).upper().replace("_", "").replace("/", "").replace("-", "")
    s = s.split(":")[-1]
    for q in _QUOTE_SUFFIXES:
        if s.endswith(q) and len(s) > len(q):
            return s[: -len(q)]
    return s


def _strict_rejection(signal: WebhookSignal, reason: str) -> Dict[str, Any]:
    """Return the same decision envelope used by downstream risk rejections."""
    _thought(
        "⛔ Risk Konseyi İptali", signal.symbol,
        f"[{signal.symbol}] Emir havada imha edildi! Sebep: {reason}. Piyasada ters giden bir şeyler var, risk alıp bütçeni yakmayacağım.",
    )
    return {
        "status": "rejected",
        "reason": reason,
        "decision": {
            "signal": signal.model_dump(),
            "risk_assessment": {
                "symbol": signal.symbol,
                "action": signal.action,
                "raw_risk_score": 100.0,
                "risk_level": "CRITICAL",
                "passed_hard_rules": False,
                "rejection_reasons": [reason],
                "adjusted_quantity": 0.0,
                "confidence_score": -100.0,
                "technical_score": 100.0,
                "macro_score": 0.0,
                "sentiment_score": 0.0,
                "hard_rule_triggers": [reason],
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
            "agent_verdict": "BLOCKED_BY_STRICT_FILTER",
        },
    }


def _real_positions(market: Optional[str] = None, ledger: bool = True) -> List[Any]:
    """Gerçek (gölge olmayan) açık/bekleyen pozisyonlar. ledger=True: yalnız geçerli defter (PAPER'da kâğıt kripto)
    -> kota/bütçe için. ledger=False: tüm defterler -> tekrar (duplicate) kontrolü için (aynı sembolü iki kez açma)."""
    out = []
    for p in getattr(live_trade_manager, "positions", {}).values():
        if p.status not in ("OPEN", "PENDING_BROKER", "PENDING_CLOSE"):
            continue
        if market is not None and str(getattr(p, "market", "")).upper() != market.upper():
            continue
        if ledger and not settings.in_ledger(p):
            continue
        out.append(p)
    return out


def _market_realized(market: str) -> Tuple[float, float]:
    """Bir piyasanın gerçekleşmiş net PnL'i ve komisyonu (gölge/senkron kayıtları hariç)."""
    pnl = comm = 0.0
    for t in getattr(live_trade_manager, "trade_history", []):
        if t.get("is_shadow") or t.get("reason") in ("CLOSED_OFFLINE_SYNC", "SIMULATION_CLOSE"):
            continue
        t_market = str(t.get("market", "")).upper()
        same = (t_market == "CRYPTO") if market == "CRYPTO" else (t_market != "CRYPTO")
        if same:
            pnl += float(t.get("net_pnl", 0.0) or 0.0)
            comm += float(t.get("alpaca_commission", 0.0) or 0.0)
    return pnl, comm


def _market_budget(market: str) -> float:
    """
    Piyasaya özel (yalıtılmış) bütçe tavanı = taban bütçe + gerçekleşmiş net PnL - komisyon.
    Eski kod tabanın altına HİÇ düşmüyordu: zarar sonrası bot, olmayan parayı tahsis etmeye devam ediyordu.
    Artık zarar bütçeyi küçültür (taban bütçenin %50'sinde tabanlanır, hesap sıfırlanmasın diye).
    """
    base = float(settings.crypto_paper_budget) if market == "CRYPTO" else float(settings.stock_budget_usd)
    pnl, comm = _market_realized(market)
    return max(base + pnl - comm, base * 0.5)


def _kelly_trades(market: str) -> List[Dict[str, Any]]:
    """Kelly için son 20 GERÇEK işlem (trade_history en yeni başta; eski kod [-20:] ile en ESKİ 20'yi alıyordu)."""
    from services.engine.source_ledger import is_autonomous
    out = []
    for t in getattr(live_trade_manager, "trade_history", []):
        if not is_autonomous(t):          # gölge ve admin MANUEL alımları botun boyutlandırmasını etkilemez
            continue
        t_market = str(t.get("market", "")).upper()
        if (t_market == "CRYPTO") == (market == "CRYPTO"):
            out.append(t)
        if len(out) >= 20:
            break
    return out


def _ind(signal: WebhookSignal, *keys, default=None):
    ind = signal.indicators or {}
    for k in keys:
        v = ind.get(k)
        if v is not None:
            try:
                f = float(v)
            except (TypeError, ValueError):
                continue
            if f != f or f in (float("inf"), float("-inf")):
                continue       # NaN/Inf göstergeler yok sayılır (NaN karşılaştırmaları kapıları açık bırakıyordu)
            return f
    return default


def _micro_sync_blocks_buy(signal: WebhookSignal, market: str) -> bool:
    """
    Uçuş öncesi mikro-senkron: broker'da bu varlık var ama yerelde yoksa çift alımı engeller.
    Yalnızca GERÇEK paraya giden rotada çalışır. Semboller TABAN VARLIĞA indirgenerek karşılaştırılır
    (Binance TR'de BTC_TRY / yerelde BTCUSDT).
    """
    if settings.paper_for(market):
        return False
    try:
        broker = get_broker("BINANCE" if market == "CRYPTO" else "ALPACA")
        if not broker:
            return False
        positions = broker.get_open_positions()
        if positions is None:
            return False
        base = _base_asset(signal.symbol)
        broker_has = any(_base_asset(p.get("symbol", "")) == base for p in positions)
        local_has = any(_base_asset(p.symbol) == base for p in _real_positions(market))
        return bool(broker_has and not local_has)
    except Exception as e:
        logger.debug(f"[MICRO-SYNC SKIP] Uçuş öncesi kontrol atlandı: {e}")
        return False


def _execute_grid_strategy(signal: WebhookSignal, council_verdict: Dict[str, Any], market: str) -> Dict[str, Any]:
    """
    HUMMINGBOT KONSEPTİ: Yatay piyasada (Ranging) komisyonu hesaba katarak ızgara değerlendirmesi.
    Not: Gerçek bir ızgara (çok kademeli limit) kurulmuyor; yatay rejim yalnızca ATR'nin maliyeti
    karşılayıp karşılamadığını sınar ve normal (ATR tabanlı) tek yönlü girişe devam edilir.
    (Eski kod burada TP'yi 0.5xATR, SL'yi 0.17xATR'ye çekip gürültüde anında stop olunmasına yol açıyordu.)
    """
    base_cost_pct = get_profile(market).round_trip_cost_pct
    atr_pct = _ind(signal, "atr_pct", "volatility", default=get_profile(market).default_atr_pct)

    # Kazanç aralığı (ATR) maliyetin 2.5 katını bile karşılamıyorsa yatay piyasada işlem anlamsız.
    if atr_pct < base_cost_pct * 2.5:
        logger.warning(f"[GRID REDDEDİLDİ] {signal.symbol} ATR ({atr_pct:.2f}%) maliyeti (%{base_cost_pct}) yeterince aşamıyor. Kârsız.")
        return _strict_rejection(signal, "GRID_UNPROFITABLE_DUE_TO_COMMISSION")

    grid_spacing = atr_pct / 3.0
    logger.info(f"🕸️ [YATAY REJİM] {signal.symbol} grid aralığı {grid_spacing:.2f}% (maliyet dahil kârlı bulundu).")
    try:
        live_trade_manager.open_shadow_position(
            symbol=signal.symbol, side="BUY",
            tp_pct=atr_pct * 1.5, sl_pct=atr_pct * 0.5,
            entry_price_override=signal.price or 0.0,
            reason=f"GRID (aralik:{grid_spacing:.2f}%)",
        )
    except Exception:
        pass
    return {
        "status": "approved_grid",
        "reason": f"Yatay rejim onaylandı. Aralık: {grid_spacing:.2f}%. Council Score: {council_verdict.get('score', 0)}",
        "symbol": signal.symbol,
        "grid_spacing_pct": grid_spacing,
        "base_cost_pct": base_cost_pct,
    }


# ---------------------------------------------------------------------------
# ÇIKIŞ HIZLI YOLU
# ---------------------------------------------------------------------------
def _process_exit(signal: WebhookSignal, market: str, action_clean: str) -> Dict[str, Any]:
    """
    SELL / CLOSE / FLAT: hiçbir giriş kapısına (konsey, spread, FOMO, piyasa saati, bayat-veri, risk)
    takılmaz. Pozisyon kapatmak riski azaltır; engellenmesi zarardır.
    """
    target = _canon(signal.symbol)
    closed_item = None
    # Giriş emri broker'da beklerken (PENDING_BROKER) gelen çıkış kaybolmasın: giriş kilidi bırakılana kadar bekle.
    if any(_canon(p.symbol) == target and p.status == "PENDING_BROKER"
           for p in list(live_trade_manager.positions.values())):
        if _ENTRY_LOCK.acquire(timeout=20):
            _ENTRY_LOCK.release()
    for pid, p in list(live_trade_manager.positions.items()):
        if _canon(p.symbol) == target and p.status in ("OPEN", "PENDING_CLOSE"):
            closed_item = live_trade_manager.close_position(pid, "TRADINGVIEW_WEBHOOK_EXIT")
            if closed_item:
                break

    orphan_note = ""
    now_t = time.time()
    orphan_ok = now_t - _orphan_close_ts.get(target, 0.0) > 30.0     # sembol başına 30 sn (SELL seli = broker seli olmasın)
    if not closed_item and not settings.paper_for(market) and orphan_ok:
        _orphan_close_ts[target] = now_t
        # Yerelde kayıt yok/kapanamadı ama gerçek rotada broker'da yetim pozisyon olabilir.
        try:
            broker = get_broker("BINANCE" if market == "CRYPTO" else "ALPACA")
            if broker:
                res = broker.close_position(signal.symbol)
                if isinstance(res, dict) and res.get("status") == "success":
                    closed_item = {"orphan_closed_on_broker": True}
                    orphan_note = " (yerelde kayıt yoktu, broker'daki pozisyon kapatıldı)"
        except Exception as e:
            logger.warning(f"[EXIT] {signal.symbol} broker kapatma denemesi başarısız: {e}")

    if not closed_item:
        # Hâlâ PENDING_BROKER (çok dilimli giriş arka planda sürüyor): çıkışı KUYRUĞA al, giriş bitince kapatılır.
        for p in list(live_trade_manager.positions.values()):
            if _canon(p.symbol) == target and p.status == "PENDING_BROKER":
                try:
                    p.exit_requested = True
                    logger.warning(f"[EXIT QUEUED] {p.symbol} giriş emri sürerken çıkış geldi; giriş tamamlanınca kapatılacak.")
                    return {"status": "success", "mode": settings.trading_mode, "market": market, "closed": False,
                            "queued": True, "message": f"{signal.symbol} çıkışı kuyruğa alındı (giriş emri sürüyor)."}
                except Exception:
                    pass

    if closed_item:
        _freqtrade_cooldowns[_canon(signal.symbol)] = time.time()
        msg = f"TradingView Canlı Çıkış Tetiklendi: {signal.symbol} pozisyonu kapatıldı.{orphan_note}"
    else:
        msg = f"TradingView Satış/Kapatma Sinyali Alındı ({signal.symbol}) - kapatılacak açık pozisyon bulunamadı."

    return {
        "status": "success",
        "mode": settings.trading_mode,
        "market": market,
        "closed": bool(closed_item),
        "message": msg,
    }


# ---------------------------------------------------------------------------
# GİRİŞ: TP/SL TEK HATTI
# ---------------------------------------------------------------------------
def _resolve_tp_sl(signal: WebhookSignal, market: str, decision: Dict[str, Any],
                   provided: bool) -> Tuple[float, float, float]:
    """
    Dönüş: (tp_pct, sl_pct, cost_pct). Net R:R doğrulanmış, pozisyon yöneticisine verilecek HEDEF yüzdeler.

    - provided=True: TradingView'in kendi TP/SL'i. Dokunulmaz; yalnızca net R:R < 1.0 ise reddedilmek üzere
      çağırana (tp,sl) aynen döner.
    - provided=False: ATR tabanlı dinamik hesap + (maliyet kadar TP) + piyasa min. net R:R.
    """
    prof = get_profile(market)
    cost = prof.round_trip_cost_pct
    price = signal.price

    if provided:
        tp_pct = (signal.take_profit - price) / price * 100.0
        sl_pct = (price - signal.stop_loss) / price * 100.0
        return round(tp_pct, 4), round(sl_pct, 4), cost

    from services.risk_engine.dynamic_sl_tp import calculate_atr_based_tp_sl
    from services.ai_agent.system_prompt import RISK_PARAMS

    is_crypto = market == "CRYPTO"
    atr_pct = _ind(signal, "volatility", "atr_pct", default=prof.default_atr_pct)
    vol_spike = _ind(signal, "volume_spike", "volume_ratio", default=1.0)
    tags = signal.macro_tags or []
    is_breakout = bool("BREAKOUT" in str(tags) or (signal.indicators or {}).get("squeeze_breakout", False))
    regime = "BEAR" if "REGIME_BEAR_TREND" in tags else "SIDEWAYS"

    tp_pct, sl_pct = calculate_atr_based_tp_sl(
        entry_price=price, atr_pct=atr_pct, is_crypto=is_crypto,
        risk_mode=settings.current_risk_mode, regime=regime, symbol=signal.symbol,
        volume_spike=vol_spike, is_breakout=is_breakout,
    )

    # Strateji etiketi geçersiz kılmaları (eskiden bu blok, TP daha önce atandığı için HİÇ çalışmıyordu)
    if "STRATEGY_MEAN_REVERSION" in tags:
        tp_pct = RISK_PARAMS.get("mean_reversion_tp_pct", 1.5)
        sl_pct = 1.0
        logger.info(f"[FINE TUNING] {signal.symbol} Mean Reversion TP (%{tp_pct}) SL (%{sl_pct}).")
    elif "STRATEGY_STATISTICAL_ARBITRAGE" in tags:
        tp_pct, sl_pct = 2.0, 1.0
        logger.info(f"[FINE TUNING] {signal.symbol} Arbitraj TP (%{tp_pct}) SL (%{sl_pct}).")

    # Maliyet kadar TP'yi uzat (net hedef korunur) ve piyasanın min. NET R:R'ını sağla.
    tp_gross = tp_pct + cost
    required_tp = prof.min_rr * (sl_pct + cost) + cost
    if tp_gross < required_tp:
        logger.info(f"[R:R FIX] {signal.symbol} ({market}) TP %{tp_gross:.2f} -> %{required_tp:.2f} (min net R:R {prof.min_rr}).")
        tp_gross = required_tp
    return round(tp_gross, 4), round(sl_pct, 4), cost


# ---------------------------------------------------------------------------
# ANA FONKSİYON
# ---------------------------------------------------------------------------
_ENTRY_LOCK = threading.RLock()
_usdtry_cache: Dict[str, float] = {"rate": 0.0, "ts": 0.0}


def _usdt_try_rate() -> float:
    """USDT/TRY paritesi (30 sn önbellek). Alınamazsa 0."""
    if _usdtry_cache["rate"] > 0 and time.time() - _usdtry_cache["ts"] < 30:
        return _usdtry_cache["rate"]
    try:
        b = get_broker("BINANCE")
        c = getattr(b, "public_client", None) or getattr(b, "client", None)
        if c is not None:
            r = float(c.get_symbol_ticker(symbol="USDTTRY").get("price", 0) or 0)
            if r > 0:
                _usdtry_cache.update(rate=r, ts=time.time())
                return r
    except Exception as e:
        logger.debug(f"[USDTTRY] oran alınamadı: {e}")
    return 0.0


def _convert_try_signal(signal: WebhookSignal) -> Optional[str]:
    """
    TRY kotalı kripto sinyalini (BTCTRY, fiyatlar TRY) USDT ölçeğine çevirir. Bütçe, ATR, tavan ve
    R:R hesapları USD cinsindendir; çevrilmezse nominal ~40 kat şişer, qty ~40 kat küçülürdü.
    Dönüş: hata kodu (reddet) veya None.
    """
    try:
        s = normalize_symbol(signal.symbol)
    except ValueError:
        return None
    if not (s.endswith("TRY") and classify_market(s) == "CRYPTO"):
        return None
    rate = _usdt_try_rate()
    if rate <= 0:
        return "TRY_QUOTE_RATE_UNAVAILABLE"
    signal.price = signal.price / rate
    # Mutlak (fiyat birimli) göstergeler de aynı kurla çevrilir; aksi halde ATR/fiyat oranı yüzlerce % olur.
    _abs_re = re.compile(r"^(atr|ema\d*|sma\d*|vwap|bb_.*|high.*|low.*|support.*|resistance.*|pivot.*|supertrend.*|macd.*|kc_.*)$")
    if signal.indicators:
        signal.indicators = {k: (v / rate if _abs_re.match(str(k).lower()) else v) for k, v in signal.indicators.items()}
    if signal.take_profit:
        signal.take_profit = signal.take_profit / rate
    if signal.stop_loss:
        signal.stop_loss = signal.stop_loss / rate
    signal.symbol = s[:-3] + "USDT"
    logger.info(f"[TRY→USDT] {s} sinyali USDT ölçeğine çevrildi (kur {rate:.4f}) -> {signal.symbol} @ {signal.price:.8f}")
    return None


def process_order(signal: WebhookSignal, risk_override: float = None) -> Dict[str, Any]:
    """
    Giriş sinyalleri tek kilit altında SIRAYLA işlenir (kota/duplicate/bütçe kontrol-sonra-işlem yarışı:
    iki eşzamanlı BUY kotayı aşabiliyor, aynı sembolde çift Binance emri açabiliyordu).
    Çıkışlar kilide takılmaz; yalnızca PENDING_BROKER bir pozisyonu kapatacaksa giriş bitene kadar kısa bekler.
    """
    act = str(signal.action).upper()
    if act in ("SELL", "CLOSE", "HOLD"):
        return _process_order_impl(signal, risk_override)
    with _ENTRY_LOCK:
        return _process_order_impl(signal, risk_override)


def _process_order_impl(signal: WebhookSignal, risk_override: float = None) -> Dict[str, Any]:
    """
    Gelen sinyali otonom analizör ajanına ve sert risk motoruna iletir.
    Onaylanan emirler anında canlı pozisyon yöneticisine ve broker köprüsüne iletilir.
    """
    action_clean = str(signal.action).upper()
    signal.action = action_clean
    if signal.macro_tags is None:
        signal.macro_tags = []
    if signal.indicators is None:
        signal.indicators = {}

    if action_clean in ENTRY_ACTIONS:
        _try_err = _convert_try_signal(signal)
        if _try_err:
            return _strict_rejection(signal, _try_err)

    market = classify_market(signal.symbol)
    sym_upper = signal.symbol.upper()

    if action_clean == "HOLD":
        return {"status": "ignored", "reason": "HOLD sinyali: işlem yapılmadı.", "symbol": signal.symbol}

    # ================================================================
    # 🇹🇷 BIST KORUMASI: Yalnızca simülasyon / öneri. Gerçek emir ASLA gönderilmez.
    # ================================================================
    if market == "BIST" and action_clean in ENTRY_ACTIONS + EXIT_ACTIONS:
        logger.info(f"🇹🇷 [BIST SİMÜLASYON] {signal.symbol} — sadece shadow simülasyon. Gerçek işlem yapılmıyor.")
        try:
            if action_clean in ENTRY_ACTIONS:
                live_trade_manager.open_shadow_position(
                    symbol=signal.symbol, side="BUY", tp_pct=3.0, sl_pct=1.5,
                    entry_price_override=signal.price or 0.0, reason="BIST_SIMÜLASYON")
        except Exception:
            pass
        return {"status": "bist_simulation_only", "symbol": signal.symbol,
                "message": f"BIST {signal.symbol} shadow simülasyona alındı. Gerçek işlem yapılmıyor."}

    # ================================================================
    # ÇIKIŞLAR: hızlı yol (hiçbir giriş kapısı uygulanmaz)
    # ================================================================
    if action_clean in EXIT_ACTIONS:
        return _process_exit(signal, market, action_clean)

    if action_clean not in ENTRY_ACTIONS:
        return {"status": "ignored", "reason": f"Desteklenmeyen aksiyon: {action_clean}", "symbol": signal.symbol}

    # ================================================================
    # GİRİŞ KAPILARI (BUY)
    # ================================================================
    profile = get_profile(market)

    # ✈️ Uçuş öncesi mikro-senkron (çift alım koruması)
    if _micro_sync_blocks_buy(signal, market):
        logger.warning(f"🚨 [MICRO-SYNC] {sym_upper} reddedildi! (Broker'da var ama yerelde yok. Çift alım önlendi.)")
        return _strict_rejection(signal, "MICRO_SYNC_PREVENTED_DUPLICATE")

    # Devre kesici: global duraklama + sembol karantinası (eskiden yalnızca JSON'daki sembol bloğu okunuyordu;
    # global 15 dk / 2 saat duraklama webhook yolunda hiç uygulanmıyordu).
    try:
        from services.risk_engine.consecutive_loss_breaker import consecutive_loss_breaker
        paused, pause_reason = consecutive_loss_breaker.is_trading_paused(_pos_symbol(signal.symbol))
        if paused:
            logger.warning(f"[LOSS BREAKER] {signal.symbol} giriş reddedildi: {pause_reason}")
            return _strict_rejection(signal, f"LOSS_BREAKER: {pause_reason}")
    except Exception as e:
        logger.debug(f"[LOSS BREAKER SKIP] {e}")

    # --- FREQTRADE COOLDOWN GUARD (10 Dakika Bekleme Süresi) ---
    last_sell_time = _freqtrade_cooldowns.get(_canon(signal.symbol), 0)
    elapsed = time.time() - last_sell_time
    if elapsed < FREQTRADE_COOLDOWN_SEC:
        remaining = FREQTRADE_COOLDOWN_SEC - elapsed
        logger.warning(f"[FREQTRADE COOLDOWN GUARD] {signal.symbol} için yeni satış yapıldı. {remaining:.0f} sn daha girilemez (İntikam işlemleri engellendi).")
        return _strict_rejection(signal, "FREQTRADE_COOLDOWN_GUARD")

    # Fast orchestration preflight: deterministic and local, no LLM/network call.
    from services.engine.decision_orchestrator import evaluate_fast_gate
    orchestration = evaluate_fast_gate(signal)
    if orchestration["hard_block"]:
        logger.warning(f"[ORCHESTRATOR BLOCK] {signal.symbol}: {orchestration['reason']}")
        return _strict_rejection(signal, orchestration["reason"])
    if orchestration.get("decision_gate") == "WAIT":
        logger.info(f"[ORCHESTRATOR WAIT - SOFTENED] {signal.symbol}: Eksik veri ({orchestration.get('missing_fields')}). Yüce Divan inisiyatifine bırakıldı.")
        signal.macro_tags.append("INCOMPLETE_DATA_WARNING")

    # 🌙 KURAL 2: NOCTURNAL FLASH CRASH GUARD & ASYA GECE KİLİDİ (TSİ 02:00 - 05:00) — SADECE KRİPTO
    # Otopsi: büyük zararların hepsi TSİ 02:30-04:30 Asya şelalesinde oluştu.
    now_trt = datetime.now(timezone.utc) + timedelta(hours=3)
    trt_hour = now_trt.hour
    is_crypto_market = market == "CRYPTO"
    clean_sym = sym_upper

    # TEK KAYNAK: services/risk_engine/session_guards.nocturnal_block (auto_runner da aynısını çağırır)
    from services.risk_engine.session_guards import nocturnal_block, warn_throttled
    _nb = nocturnal_block(clean_sym, is_crypto_market, _ind(signal, "volume_ratio", default=0.0), trt_hour)
    if _nb:
        warn_throttled(logger, "NIGHT LOCK", clean_sym, f"🌙 [NIGHT LOCK] {signal.symbol} gece seansında (TSİ {now_trt.strftime('%H:%M')}): {_nb[1]}. YENİ ALIM KİLİTLİ.")
        return _strict_rejection(signal, _nb[0])

    # 05:00 - 09:00 TRT: Sabah seansı sığ likidite kalkanı (kripto)
    if is_crypto_market and 5 <= trt_hour < 9:
        v_rat = _ind(signal, "volume_ratio", default=1.0)
        if v_rat < 0.8:
            logger.warning(f"[ASIAN SESSION TRAP] {signal.symbol} sabah seansında aşırı sığ hacim ({v_rat:.2f} < 0.8).")
            return _strict_rejection(signal, "ASIAN_SESSION_LOW_LIQUIDITY_TRAP")

    # [DARWIN FIX-1] PANIC_CRASH MUTLAK ENGEL (HARD VETO) — tüm piyasalar
    try:
        from services.engine.darwin_evolution_engine import darwin_evolution_engine
        current_regime = getattr(darwin_evolution_engine, "_last_known_regime", None)
        if current_regime in ["PANIC_CRASH", "CRASH", "CAPITULATION"]:
            logger.warning(f"[PANIC_CRASH HARD VETO] {signal.symbol} -- Piyasa ÇÖKÜŞ rejiminde ({current_regime})! Alım kilitlendi.")
            return _strict_rejection(signal, f"PANIC_CRASH_HARD_VETO: Piyasa {current_regime} rejiminde")
    except Exception:
        pass  # Evolution engine import hatası -- devam et, konsey yakalar

    # 🇹🇷 TR GERÇEK ADAYI (PAPER modda kripto + auto_runner tr_live bayrağı): TR'nin AYRI kotası (tr_live_max_positions) ve TL bütçesi
    # vardır ve 6b'de gerçek bakiyeyle yeniden doğrulanır. Kâğıt defterin kotası/bütçesi dolu diye TR adayı burada elenmez; yalnız
    # 'kâğıt dolu' işaretlenir. TR reddederse kâğıda DÜŞÜLMEZ (kâğıt kotası aşılmaz) -> PAPER_FULL ile reddedilir.
    _tr_flag = bool(market == "CRYPTO" and settings.is_paper and (signal.indicators or {}).get("tr_live"))
    _paper_full = ""

    # [DARWIN DİSİPLİNİ] PORTFÖY KOTASI — GERÇEK pozisyonlar üzerinden, piyasa BAŞINA ayrı.
    # (Eski kod `shadow_positions` sayıyordu ve yerel import gölgelemesi yüzünden hata yutulup kota hiç çalışmıyordu.)
    try:
        # Toplam portföy kotası TÜM defterleri sayar (gerçek hesap riski dahil); piyasa kotası yalnız geçerli defteri sayar.
        real_all = _real_positions(ledger=False)
        if len(real_all) >= settings.quota_total:
            return _strict_rejection(signal, f"PORTFOLIO_QUOTA_FULL: Toplam {len(real_all)}/{settings.quota_total} pozisyon doldu")
        market_quota = settings.max_positions_for(market)
        same_market_count = sum(1 for p in _real_positions() if str(getattr(p, "market", "")).upper() == market)
        if same_market_count >= market_quota and _tr_flag:
            _paper_full = f"kâğıt kota {same_market_count}/{market_quota}"
        elif same_market_count >= market_quota:
            logger.warning(f"[PORTFÖY KOTASI] {signal.symbol} ({market}) -- {same_market_count}/{market_quota} dolu. Yeni alım reddedildi.")
            return _strict_rejection(signal, f"CORRELATION_LIMIT: {market} piyasasında max {market_quota} pozisyon doldu")
        if any(_canon(p.symbol) == _canon(signal.symbol) for p in _real_positions(ledger=False)):
            return _strict_rejection(signal, "DUPLICATE_POSITION: Bu sembolde zaten açık pozisyon var")
    except Exception as quota_err:
        logger.error(f"[PORTFÖY KOTASI HATA] {quota_err}")
        return _strict_rejection(signal, "QUOTA_CHECK_FAILED_FAIL_CLOSED")   # kota doğrulanamıyorsa GİRME

    # === [ASTRA 6] YÜCE DİVAN KONTROLÜ ===
    council_verdict = council_engine.convene(signal)
    council_mode = council_verdict.get("mode", "DIRECTIONAL")

    if council_mode == "FLASH":
        # Kilit figür tetiklemesi: KONSEY puan barajı atlanır, ancak aşağıdaki piyasa saati,
        # risk motoru, bütçe, spread ve R:R kapıları YİNE uygulanır.
        logger.warning(f"🚨 [FLASH OVERRIDE] {signal.symbol} - sosyal tetikleyici; konsey puanı atlandı (diğer kapılar aktif).")
        if not council_verdict.get("approved", False):
            return _strict_rejection(signal, council_verdict["reason"])
    elif council_mode == "GRID":
        grid_res = _execute_grid_strategy(signal, council_verdict, market)
        if grid_res.get("status") == "rejected":
            return grid_res
        signal.macro_tags.append("REGIME_RANGE_GRID")
    else:
        if not council_verdict["approved"]:
            logger.warning(f"[YÜCE DİVAN VETOSU] {signal.symbol} REDDEDİLDİ. Neden: {council_verdict['reason']}")
            return _strict_rejection(signal, council_verdict["reason"])
        logger.info(f"[YÜCE DİVAN ONAYI] {signal.symbol} KONSENSÜS ({council_verdict.get('score', 0):.1f} Puan). YÖNLÜ işleme devam.")

    # 0. VERİ DOĞRULAMA
    if signal.price is None or signal.price <= 0:
        return {"status": "rejected", "reason": "NULL_OR_INVALID_PRICE", "symbol": signal.symbol, "price": signal.price}
    if signal.quantity is None or signal.quantity <= 0:
        return {"status": "rejected", "reason": "NULL_OR_INVALID_QUANTITY", "symbol": signal.symbol, "quantity": signal.quantity}

    live_high = _ind(signal, "high_24h", default=signal.price)
    if live_high and live_high > 0 and signal.price > live_high * 1.15:
        logger.warning(f"[ANOMALY DETECTED] {signal.symbol} — Fiyat (${signal.price}) 24h yüksek (${live_high}) üzerinde %15+ sapma.")

    # GUARDIAN DROP: gün içinde %15+ serbest düşüşte bıçak tutulmaz
    if _ind(signal, "change_pct", default=0.0) <= -15.0:
        logger.warning(f"[GUARDIAN DROP MODE] {signal.symbol} günlük düşüşü %{_ind(signal, 'change_pct'):.1f}. Falling knife alınmaz!")
        return _strict_rejection(signal, "GUARDIAN_DROP_KNIFE")

    # 0.5 PİYASA SAATİ KORUMASI (yalnızca girişler için politika kapıları)
    is_open, msg, mkt_details = market_hours_validator.is_market_open(signal.symbol)
    if not is_open:
        logger.warning(f"[MARKET CLOSED] {signal.symbol} seans dışı / giriş yasağı: {msg}")
        return {"status": "rejected", "reason": "MARKET_CLOSED", "symbol": signal.symbol, "message": msg}
    session = mkt_details.get("session", "REGULAR")
    in_extended_hours = session in ("PRE_MARKET", "POST_MARKET")

    if market_hours_validator.is_nasdaq_opening_gap_phase(signal.symbol):
        if "NASDAQ_OPENING_GAP_RISK" not in signal.macro_tags:
            signal.macro_tags.append("NASDAQ_OPENING_GAP_RISK")

    # 0.7 YUMUŞAK İNDİKATÖR KATMANLARI (etiketleme; engellemez)
    ind = signal.indicators
    ema200 = ind.get("ema200")
    if ema200 is not None and signal.price > 0:
        if signal.price > ema200:
            signal.macro_tags.append("REGIME_BULL_TREND")
        else:
            signal.macro_tags.append("REGIME_BEAR_TREND")
            signal.macro_tags.append("EMA200_DOWNTREND_WARNING")
    rsi = ind.get("rsi")
    if rsi is not None and rsi > 70:
        signal.macro_tags.append("RSI_OVERBOUGHT_WARNING")
    adx = ind.get("adx")
    if adx is not None:
        if adx < 20:
            signal.macro_tags.append("REGIME_CHOPPY_RANGING")
        elif adx > 40:
            signal.macro_tags.append("REGIME_HIGH_VOLATILITY")
    macd, macd_signal = ind.get("macd"), ind.get("macd_signal")
    if macd is not None and macd_signal is not None and (macd - macd_signal) < 0:
        signal.macro_tags.append("MACD_BEARISH_WARNING")

    # 1. Ajan analizi ve dereceli risk değerlendirmesi
    decision = analyzer_agent.analyze_and_evaluate(signal)
    decision["orchestration"] = orchestration
    risk_assessment = decision["risk_assessment"]

    # 2. Sert kural blokajı
    if not risk_assessment["passed_hard_rules"]:
        logger.warning(f"[ORDER BLOCKED] {signal.symbol} ({signal.action}) RİSK MOTORUNDA ENGELLENDİ! Reasons: {risk_assessment['rejection_reasons']}")
        return {"status": "rejected", "reason": "BLOCKED_BY_HARD_RISK_RULES", "decision": decision}

    # Risk motorunun pozisyon çarpanı (RULE_POSITION_DOWNSCALE_* / ödül artışı). Eskiden hesaplanıyor ama
    # hiçbir yerde uygulanmıyordu: yüksek riskli sinyal de tam boyutla açılıyordu.
    base_qty = float(signal.quantity) if signal.quantity else 1.0
    risk_scale = float(risk_assessment["adjusted_quantity"]) / base_qty if base_qty > 0 else 1.0
    risk_scale = max(0.1, min(risk_scale, 1.25))
    try:                                                   # Makro radar: olay öncesi/sürpriz/flaş döneminde yeni giriş küçülür
        from services.engine.macro_event_radar import macro_event_radar
        _def = macro_event_radar.get_defense()
        if _def["level"] >= 1:
            risk_scale = max(0.05, risk_scale * _def["size_mult"])
            logger.warning(f"🛡️ [MACRO RADAR] L{_def['level']} giriş büyüklüğü x{_def['size_mult']}: {'; '.join(_def['reasons'][:2])}")
    except Exception as _me:
        logger.debug(f"[MACRO RADAR] sizing atlandı: {_me}")

    try:                                                   # Piyasa koklama: ÖLÇÜLMÜŞ bağlam beklentisi (n>=30) giriş büyüklüğünü [0.6,1.15] ölçekler
        from services.engine.market_sniffer import market_sniffer
        from core.markets import classify_market as _cmk
        _adv = market_sniffer.advice(_cmk(signal.symbol))
        if _adv["size_mult"] != 1.0:
            risk_scale = max(0.05, risk_scale * _adv["size_mult"])
            logger.warning(f"👃 [KOKLAMA] {signal.symbol} bağlam beklentisine göre giriş büyüklüğü x{_adv['size_mult']}: {'; '.join(_adv['notes'][:1])}")
    except Exception as _se:
        logger.debug(f"[KOKLAMA] sizing atlandı: {_se}")

    confidence_score = 0.5
    if "skills_audit" in decision and "overall_skill_score" in decision["skills_audit"]:
        confidence_score = float(decision["skills_audit"]["overall_skill_score"]) / 100.0

    # 3. SPREAD KONTROLÜ (piyasaya göre AYRI limit; makas alınamazsa hisse için bekle, kripto için atla)
    try:
        from services.broker.alpaca_client import alpaca_client
        spread_pct = alpaca_client.get_bid_ask_spread(signal.symbol)
        limit_pct = spread_limit_for(signal.symbol)
        if in_extended_hours:
            limit_pct = limit_pct * 1.5   # genişletilmiş saatte makaslar doğal olarak geniştir ama sınırsız değildir
        if spread_pct is not None and spread_pct > limit_pct:
            logger.warning(f"[SPREAD BLOCK] {signal.symbol} ({market}) spread=%{spread_pct:.4f} limit=%{limit_pct:.2f} — reddedildi.")
            return {"status": "rejected", "reason": "SPREAD_TOO_WIDE", "symbol": signal.symbol}
    except Exception as exc:
        logger.debug(f"[SPREAD SKIP] {signal.symbol}: {exc}")

    # 4. FOMO KALKANI (canlı fiyat ile sinyal fiyatı arası kayma)
    try:
        live_price = 0.0
        if market == "CRYPTO":
            try:
                bb = get_broker("BINANCE")
                if bb:
                    rp = bb.get_realtime_prices([sym_upper])
                    for k, v in (rp or {}).items():
                        if _base_asset(k) == _base_asset(sym_upper):
                            cand = float(v.get("price", 0.0)) if isinstance(v, dict) else float(v)
                            if str(k).upper().endswith("TRY"):
                                # TR çifti TRY fiyatı verir; sinyal USDT ölçeğinde -> kurla çevir (eskiden %50 eşiği
                                # nedeniyle FOMO kalkanı Binance TR'de fiilen kapalıydı).
                                _r = _usdt_try_rate()
                                cand = cand / _r if _r > 0 else 0.0
                            if cand > 0:
                                live_price = cand
                                if not str(k).upper().endswith("TRY"):
                                    break
            except Exception as bexc:
                logger.debug(f"[BINANCE LIVE PRICE ERROR] {bexc}")
        if not live_price or live_price <= 0:
            live_price = live_trade_manager.market_prices.get(signal.symbol, {}).get("price")

        if live_price and live_price > 0 and signal.price > 0:
            slippage_pct = ((live_price - signal.price) / signal.price) * 100.0
            # |sapma| > %50 => para birimi uyuşmazlığı (ör. TRY çifti vs USDT sinyal). Koruma atlanır; sahte red üretme.
            if abs(slippage_pct) > 50.0:
                logger.info(f"[FOMO GUARD SKIP] {signal.symbol}: fiyat ölçeği uyuşmuyor (sinyal {signal.price}, canlı {live_price}).")
            else:
                atr_for_fomo = _ind(signal, "atr_pct", "volatility", default=1.8)
                fomo_limit = max(0.8, atr_for_fomo * 0.3)
                if slippage_pct < -max(3.0, fomo_limit * 2.0):
                    # Canlı fiyat sinyalin belirgin ALTINDA: sinyal bayat veya haber çöküşü; bayat fiyattan boyutlandırma yapma.
                    logger.warning(f"🚫 [GAP-DOWN GUARD] {signal.symbol} canlı fiyat sinyalin %{abs(slippage_pct):.2f} altında. Reddedildi!")
                    return {"status": "rejected", "reason": "STALE_SIGNAL_GAP_DOWN", "symbol": signal.symbol}
                if slippage_pct > fomo_limit:
                    logger.warning(f"🚫 [FOMO GUARD] {signal.symbol} slippage %{slippage_pct:.2f} (Limit: %{fomo_limit:.2f}). Reddedildi!")
                    _thought("🚫 FOMO KALKANI", signal.symbol,
                             f"Sinyal fiyatı ${signal.price}, Canlı ${live_price} (+%{slippage_pct:.2f}). Uçan koine atlamıyoruz, iptal.", "ERROR")
                    return {"status": "rejected", "reason": "FOMO_SLIPPAGE", "symbol": signal.symbol}
    except Exception as e:
        logger.debug(f"[FOMO GUARD SKIP] {signal.symbol}: {e}")

    # 5. TP/SL — TEK HAT
    provided = bool(signal.take_profit and signal.stop_loss
                    and signal.take_profit > signal.price > signal.stop_loss > 0)
    tp_pct, sl_pct, cost_pct = _resolve_tp_sl(signal, market, decision, provided)
    rr_net = net_rr(tp_pct, sl_pct, cost_pct)
    if provided:
        logger.info(f"[TP/SL SYNC] {signal.symbol} — sinyaldeki hedefler: TP=%{tp_pct:.2f} SL=%{sl_pct:.2f} (net R:R {rr_net:.2f})")
    if rr_net < HARD_FLOOR_NET_RR:
        logger.warning(f"[R:R REJECT] {signal.symbol} ({market}) net R:R {rr_net:.2f} < {HARD_FLOOR_NET_RR} "
                       f"(TP %{tp_pct:.2f} / SL %{sl_pct:.2f} / maliyet %{cost_pct:.2f}). Beklenen değer negatif.")
        return _strict_rejection(signal, f"NEGATIVE_EDGE_NET_RR_{rr_net:.2f}")

    atr_abs = _ind(signal, "atr", default=0.0)
    if not atr_abs or atr_abs <= 0:
        atr_pct_for_abs = _ind(signal, "atr_pct", "volatility", default=profile.default_atr_pct)
        atr_abs = signal.price * (atr_pct_for_abs / 100.0)
    signal.take_profit = round(signal.price * (1 + tp_pct / 100.0), 8)
    signal.stop_loss = round(signal.price * (1 - sl_pct / 100.0), 8)

    # 6. POZİSYON BOYUTLANDIRMA — piyasaya özel yalıtılmış bütçe
    risk_pct = risk_override * 100.0 if risk_override is not None else 1.0
    if market == "NASDAQ" and market_hours_validator.is_nasdaq_closing_soon(signal.symbol):
        risk_pct *= 0.5
        logger.info(f"[OVERNIGHT SHIELD] {signal.symbol} kapanışa yakın: risk %{risk_pct}'e düşürüldü.")
    if in_extended_hours:
        risk_pct *= 0.5   # genişletilmiş saat: ince tahta, broker tarafı stop/bracket yok -> yarı risk
        logger.info(f"[EXT-HOURS SHIELD] {signal.symbol} {session}: risk yarıya indirildi (%{risk_pct}).")

    max_global_exposure = _market_budget(market)
    total_exposure = sum(p.nominal_value for p in _real_positions(market))
    available_budget = max_global_exposure - total_exposure

    if market == "CRYPTO":
        trade_pct = max(settings.max_capital_per_trade_pct, 15.0)
        max_per_trade = max(max_global_exposure * (trade_pct / 100.0), 50.0)
        # ⚖️ VOLATİLİTE PARİTESİ: majörler $250, oynak altcoinler $100-$135
        if is_major_crypto(signal.symbol):
            crypto_cap = 250.0
        else:
            crypto_cap = 100.0 if _ind(signal, "atr_pct", "volatility", default=2.5) >= 3.5 else 135.0
        max_per_trade = min(max_per_trade, crypto_cap)
        logger.info(f"⚖️ [VOLATİLİTE PARİTESİ] {signal.symbol} kripto tavanı: ${max_per_trade:.2f}")
    else:
        try:
            from services.risk_engine.kelly_criterion import kelly_engine
            kelly_pct = kelly_engine.calculate_allocation_pct(_kelly_trades("NASDAQ"), ai_score=5.0)
            max_per_trade = max_global_exposure * kelly_pct
        except Exception as e:
            logger.debug(f"[KELLY SKIP] {e}")
            max_per_trade = max_global_exposure / max(1, settings.quota_nasdaq * 3)

    risk_amount = max_global_exposure * (risk_pct / 100.0)          # AYNI piyasanın bütçesine göre %risk
    # Gerçek SL, pozisyon yöneticisinde varlık arketipinin yapısal SL'si ile genişleyebilir (ör. NEAR %5).
    # Boyutlandırma bu NİHAİ mesafeye göre yapılmazsa gerçek risk hedeflenen %1'in üstüne çıkar.
    effective_sl_pct = sl_pct
    try:
        from services.risk_engine.levels import finalize_levels, plan_for
        _ftp, effective_sl_pct, _lv = finalize_levels(signal.symbol, market, signal.price, atr_abs, tp_pct, sl_pct,
                                                      plan=plan_for(signal.symbol))
        logger.info(f"[LEVELS] {signal.symbol}: nihai TP %{_ftp:.2f} / SL %{effective_sl_pct:.2f} (net R:R {_lv['net_rr']:.2f}, arketip {_lv['archetype']})")
    except Exception as _ae:
        logger.debug(f"[SIZING] nihai seviye hesaplanamadı: {_ae}")
    per_unit_risk = signal.price * (effective_sl_pct / 100.0)
    if per_unit_risk <= 0:
        return _strict_rejection(signal, "INVALID_STOP_DISTANCE")

    raw_qty = risk_amount / per_unit_risk
    desired_capital = raw_qty * signal.price * max(risk_scale, 1.0)   # ödül artışı bütçe tavanından önce
    desired_capital = min(desired_capital, max_per_trade)
    desired_capital *= min(risk_scale, 1.0)                           # küçültme tavandan SONRA (tavan baskın olsa da etkili)
    allowed_capital = min(desired_capital, available_budget)
    if _tr_flag and allowed_capital < 10.0:
        # TR adayı: kâğıt dolar bütçesi TR emrini sınırlamaz (TL bütçesi 6b'de uygulanır); risk tavanlı istenen tutar korunur
        _paper_full = _paper_full or f"kâğıt bütçe ${total_exposure:.0f}/${max_global_exposure:.0f}"
        allowed_capital = desired_capital

    if allowed_capital < 10.0:
        logger.warning(f"[BUDGET REJECT] {signal.symbol} ({market}) bütçe kalmadı. (Açık: ${total_exposure:.2f} / Limit: ${max_global_exposure:.2f})")
        return _strict_rejection(signal, "INSUFFICIENT_GLOBAL_BUDGET")

    qty_override = allowed_capital / signal.price

    # Genişletilmiş saatte kesirli hisse yok -> tam sayıya in; 1 adet bile tavanı aşıyorsa girme.
    if market == "NASDAQ" and in_extended_hours:
        whole = float(int(qty_override))
        if whole < 1.0:
            if signal.price <= min(max_per_trade, available_budget):
                whole = 1.0
            else:
                return _strict_rejection(signal, "EXT_HOURS_CANNOT_AFFORD_WHOLE_SHARE")
        qty_override = whole
        allowed_capital = qty_override * signal.price

    logger.info(f"[RISK SIZING] {signal.symbol} ({market}) %{risk_pct:.2f} risk, ölçek x{risk_scale:.2f} -> qty {qty_override:.4f} (${allowed_capital:.2f})")

    # 6b. BİNANCE TR GERÇEK GİRİŞ (kullanıcı politikası): auto_runner bayrak koyar; ROUTER bütçe/kota/liste/hedefi YENİDEN doğrular
    # (bayrağa körü körüne güvenilmez). Geçmezse giriş KÂĞIT defterine düşer. Bütçe: toplam tr_live_budget_try TL, en çok tr_live_max_positions varlık.
    tr_live = False
    if market == "CRYPTO" and settings.is_paper and (signal.indicators or {}).get("tr_live"):
        try:
            from services.engine import tr_live_gate as _trg
            try:
                from services.engine.darwin_evolution_engine import darwin_evolution_engine as _dwe
                _reg = str(getattr(_dwe, "_last_known_regime", "") or "")
            except Exception:
                _reg = ""
            _auth = _trg.authorize(signal.symbol, tp_pct, cost_pct, live_trade_manager.positions.values(), regime=_reg,
                                   quality=float((signal.indicators or {}).get("tr_live_quality", 0.5)))
            if _auth["ok"]:
                _alloc_usd = float(_auth["caps"]["alloc_try"]) / float(_auth["usdtry"])
                allowed_capital = min(allowed_capital, _alloc_usd)          # varlık başına TL tavanı + kalan bütçe
                if allowed_capital * float(_auth["usdtry"]) >= _trg.MIN_ORDER_TRY:
                    qty_override = allowed_capital / signal.price
                    tr_live = True
                    logger.warning(f"🇹🇷 [TR LIVE GİRİŞ] {signal.symbol}: GERÇEK Binance TR emri | ${allowed_capital:.2f} (~{allowed_capital * float(_auth['usdtry']):.0f} TL) "
                                   f"| kota {_auth['caps']['count']}/{_auth['caps']['max_positions']} | kalan bütçe {_auth['caps']['remaining_try']:.0f} TL")
                else:
                    logger.info(f"[TR LIVE] {signal.symbol}: tutar asgarinin altında; kâğıt girişe düşüyor.")
            else:
                logger.info(f"[TR LIVE] {signal.symbol}: gerçek giriş reddedildi ({_auth['reason']}); kâğıt girişe düşüyor.")
        except Exception as _tre:
            logger.error(f"[TR LIVE] {signal.symbol}: kapı hatası ({_tre}); GÜVENLİ taraf: kâğıt giriş.")
            tr_live = False
    if _paper_full and not tr_live:
        logger.info(f"[TR LIVE] {signal.symbol}: gerçek giriş yok ve {_paper_full} -> kâğıda düşülmez.")
        return _strict_rejection(signal, f"PAPER_FULL_TR_REJECTED: {_paper_full}")

    # Gerekçe günlüğü (öğrenme verisi)
    try:
        reasoning_dir = os.path.join("data", "reasoning_logs")
        os.makedirs(reasoning_dir, exist_ok=True)
        with open(os.path.join(reasoning_dir, f"{signal.symbol}_{int(time.time())}.json"), "w", encoding="utf-8") as rf:
            json.dump({
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "symbol": signal.symbol, "market": market, "action": action_clean,
                "capital_usd": round(allowed_capital, 2), "market_budget_usd": round(max_global_exposure, 2),
                "risk_pct": round(risk_pct, 3), "risk_scale": round(risk_scale, 3),
                "tp_pct": tp_pct, "sl_pct": sl_pct, "cost_pct": cost_pct, "net_rr": round(rr_net, 3),
                "confidence": round(confidence_score * 100.0, 1),
                "council_score": council_verdict.get("score"), "session": session,
            }, rf, ensure_ascii=False, indent=2)
    except Exception:
        pass

    # 7. YEREL POZİSYON (nihai TP/SL seviyelerini pozisyon yöneticisi üretir)
    pos = live_trade_manager.open_position(
        symbol=signal.symbol,
        capital=allowed_capital,
        side="BUY",
        tp_pct=tp_pct,
        sl_pct=sl_pct,
        entry_price_override=signal.price,
        atr_value=atr_abs,
        use_chandelier_exit=True,
        qty_override=qty_override,
        status="PENDING_BROKER" if settings.trading_mode in ["LIVE", "PAPER"] else "OPEN",
        confidence_score=round(confidence_score * 100.0, 2),
        entry_indicators=signal.indicators or {},
        live_tr=tr_live,
    )

    if pos:
        try:
            from services.engine.thesis_ledger import thesis_ledger
            thesis_ledger.open(pos)        # geçersizlik koşulları (yalnız ölçer; çıkış vermez)
        except Exception:
            pass
        exec_message = f"TradingView Canlı Alış Tetiklendi: {pos.symbol} @ ${pos.entry_price} (Hedef: ${pos.target_profit_price}, Stop: ${pos.stop_loss_price})"
        try:
            from services.engine.trade_journal_learning import trade_journal_engine
            trade_journal_engine.record_live_execution(
                symbol=pos.symbol, market=pos.market, side=pos.side,
                entry_price=pos.entry_price, quantity=pos.quantity,
                entry_reasons=[f"Score: {risk_assessment.get('raw_risk_score', 0):.1f} | Verdict: EXECUTE | {action_clean}"],
                risk_score=risk_assessment.get("raw_risk_score", 0.0),
            )
        except Exception as je:
            logger.warning(f"[JOURNAL WARN] Trade journal kaydı başarısız: {je}")
    else:
        exec_message = f"TradingView Alım Sinyali Alındı ({signal.symbol}) - Kasa dolu / pozisyon yöneticisi reddetti."

    # 8. İLETİM MODUNA GÖRE BROKER YÖNLENDİRME
    if not pos:
        logger.warning(f"[POSITION] {signal.symbol} yerel pozisyon açılamadı (kasa/kota/cooldown).")
        return {"status": "rejected", "reason": "LOCAL_POSITION_FAILED", "decision": decision}

    if settings.trading_mode == "SIMULATION":
        logger.info(f"[SIMULATION EXECUTION] {signal.action} {qty_override:.4f} {signal.symbol} @ ${signal.price}")
        return {"status": "success", "mode": "SIMULATION", "message": exec_message, "decision": decision}

    if settings.trading_mode not in ("LIVE", "PAPER"):
        _rollback_position(pos, "UNKNOWN_TRADING_MODE")
        logger.error(f"Unknown TRADING_MODE: {settings.trading_mode}")
        return {"status": "error", "message": "System configuration error", "decision": decision}

    if not pos:
        logger.warning(f"[BROKER ROTATION] {signal.symbol} yerel pozisyon açılamadı. Broker emri iptal edildi.")
        return {"status": "rejected", "reason": "LOCAL_POSITION_FAILED", "decision": decision}

    # 🧪 PAPER KRİPTO: Binance TR'de testnet yok ve istemci paper bayrağını yok sayar (her zaman canlı borsa).
    # Bu yüzden PAPER modda kripto emri BORSAYA GÖNDERİLMEZ; pozisyon yalnız yerel kâğıt defterinde açılır
    # (is_paper=True) ve çıkışı da broker'a gitmez. Gerçek Binance pozisyonları (is_paper=False) etkilenmez.
    if market == "CRYPTO" and settings.is_paper and not tr_live:
        pos.is_paper = True
        pos.status = "OPEN"
        pos.broker_order_id = None
        live_trade_manager.save_state()
        logger.info(f"🧪 [PAPER KRİPTO] {signal.symbol} kâğıt pozisyon açıldı (borsaya emir gönderilmedi).")
        return {"status": "success", "mode": "PAPER", "market": market,
                "message": f"[PAPER KRİPTO] {exec_message}", "decision": decision}

    target_broker_name = "BINANCE" if market == "CRYPTO" else "ALPACA"
    broker_paper = settings.paper_for(market)
    logger.info(f"🔄 [ROTASYON] {signal.symbol} ({market}) -> {target_broker_name} "
                f"({'PAPER/TESTNET' if broker_paper else 'LIVE/GERÇEK'}) | trading_mode={settings.trading_mode}")
    broker = get_broker(target_broker_name)

    if not broker:
        _rollback_position(pos, "BROKER_UNAVAILABLE")
        return {"status": "rejected", "reason": "BROKER_UNAVAILABLE", "decision": decision}

    if getattr(pos, "broker_order_id", None):
        logger.info(f"[BROKER] {signal.symbol} zaten pozisyon yöneticisi tarafından iletildi; ikinci emir atlanıyor.")
    else:
        # Broker emri YEREL POZİSYONUN NİHAİ seviyeleriyle gönderilir (eskiden farklı hesaplanıyor, DESYNC oluşuyordu).
        res = _submit_entry(broker, pos, qty_override, signal.price)
        if res.get("status") == "error":
            logger.error(f"[BROKER REJECTED] {target_broker_name}: {res.get('message')}")
            return {"status": "rejected", "reason": "BROKER_ORDER_FAILED",
                    "message": res.get("message", "Broker order failed"), "decision": decision}

    return {
        "status": "success",
        "mode": "LIVE" if not broker_paper else "PAPER",
        "market": market,
        "message": f"[{target_broker_name} {'LIVE' if not broker_paper else 'PAPER'} BROKER ROUTED] {exec_message}",
        "decision": decision,
    }


# ---------------------------------------------------------------------------
# Broker emri
# ---------------------------------------------------------------------------
def _rollback_position(pos, reason: str):
    """Broker emri gönderilemediyse yerel hayalet pozisyonu bütçeyi iade ederek geri al."""
    try:
        logger.info(f"[ROLLBACK] {pos.symbol}: {reason}. Bütçe iade ediliyor (hayalet pozisyon önlendi).")
        live_trade_manager.close_position(pos.id, "NETWORK_ERROR_ROLLBACK")
        live_trade_manager.positions.pop(pos.id, None)
        live_trade_manager.save_state()
    except Exception as e:
        logger.error(f"[ROLLBACK ERROR] {pos.symbol}: {e}")


def _submit_entry(broker, pos, qty: float, signal_price: float) -> Dict[str, Any]:
    """
    Giriş emrini gönderir. TP/SL = pozisyonun NİHAİ seviyeleri.
    Tek dilimli emirler (kripto tavanları gereği fiilen hepsi) SENKRON çalışır: gerçek sonuç çağırana döner.
    Çok dilimli (>$500) emirler arka plan iş parçacığında dilimlenir.
    Kısmi başarısızlıkta (en az bir dilim doldu) pozisyon KORUNUR ve gerçekleşen miktara küçültülür;
    eski kod tamamını geri alıp broker'da sahipsiz (hayalet) bakiye bırakıyordu.
    """
    tp_price, sl_price = pos.target_profit_price, pos.stop_loss_price
    slices = 3 if qty * signal_price > 500 else 1
    slice_qty = qty / slices

    def _run() -> Dict[str, Any]:
        order_ids: List[str] = []
        try:
            for i in range(slices):
                if i > 0:
                    time.sleep(3.0)   # hacimsiz tahtada fiyatın oturması için
                else:
                    time.sleep(random.uniform(0.05, 0.2))
                logger.info(f"[TWAP] {pos.symbol} parça {i+1}/{slices} (miktar {slice_qty:.4f})")
                r = broker.place_bracket_order(pos.symbol, "BUY", slice_qty, tp_price, sl_price, limit_price=signal_price)
                if not r or r.get("status") == "error":
                    msg = (r or {}).get("message", "unknown")
                    logger.error(f"[TWAP ERROR] {pos.symbol} parça {i+1} hata: {msg}")
                    if not order_ids:
                        _rollback_position(pos, f"ilk dilim başarısız: {msg}")
                        return {"status": "error", "message": msg}
                    # kısmi doluluk: pozisyonu gerçekleşen miktara indir, koru
                    done = len(order_ids)
                    pos.quantity = round(slice_qty * done, 8)
                    pos.nominal_value = round(pos.quantity * pos.entry_price, 2)
                    pos.status = "OPEN"
                    pos.broker_order_id = ",".join(order_ids)
                    live_trade_manager.save_state()
                    logger.warning(f"[TWAP PARTIAL] {pos.symbol}: {done}/{slices} dilim doldu; pozisyon kısmi miktarla korundu.")
                    return {"status": "success", "partial": True, "order_id": pos.broker_order_id}
                if r.get("order_id"):
                    order_ids.append(str(r["order_id"]))
            pos.status = "OPEN"
            if order_ids:
                pos.broker_order_id = ",".join(order_ids)
            if getattr(pos, "exit_requested", False):
                threading.Timer(0.5, lambda: live_trade_manager.close_position(pos.id, "TRADINGVIEW_WEBHOOK_EXIT")).start()
            # Kısmi dolum: broker gerçekleşen miktarı bildirdiyse yerel miktarı ona indir (yoksa yerel qty şişik kalır
            # ve kapatma/PnL/bütçe hesapları gerçeği yansıtmaz).
            try:
                ex = r.get("executed_qty")
                if ex is not None and 0 < float(ex) < slice_qty * slices * 0.999 and slices == 1:
                    logger.warning(f"[PARTIAL FILL] {pos.symbol}: istenen {slice_qty}, gerçekleşen {ex}. Yerel miktar düşürüldü.")
                    pos.quantity = float(ex)
                    pos.nominal_value = round(pos.quantity * pos.entry_price, 2)
                if r.get("protected") is False:
                    logger.warning(f"[KORUMASIZ] {pos.symbol}: borsa tarafı TP/SL (OCO) kurulamadı; YEREL stop takibi tek koruma.")
            except Exception:
                pass
            live_trade_manager.save_state()
            logger.info(f"[TWAP SUCCESS] {pos.symbol} OPEN. Broker IDs: {pos.broker_order_id}")
            return {"status": "success", "order_id": pos.broker_order_id}
        except Exception as e:
            logger.error(f"[TWAP EXCEPTION] {pos.symbol}: {e}")
            if order_ids:
                pos.status = "OPEN"
                pos.broker_order_id = ",".join(order_ids)
                live_trade_manager.save_state()
                return {"status": "success", "partial": True, "order_id": pos.broker_order_id}
            _rollback_position(pos, f"istisna: {e}")
            return {"status": "error", "message": str(e)}

    if slices == 1:
        return _run()
    threading.Thread(target=_run, daemon=True).start()
    return {"status": "success", "message": f"TWAP başlatıldı ({slices} dilim)"}
