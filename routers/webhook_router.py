import hmac
import time
import asyncio
from fastapi import APIRouter, Depends, Request, HTTPException, status
from fastapi.responses import JSONResponse
from core.security import verify_ip, verify_passphrase
from core.logger import logger
from core.markets import classify_market, spread_limit_for
from schemas.webhook import WebhookSignal
from services.order_router import process_order
from core.config import settings
from services.broker.alpaca_client import alpaca_client

router = APIRouter()

# Debounce cache: { "SIGNAL_ID": timestamp_of_insertion }
processed_signals = {}
signal_flood_tracker = {}  # Senaryo 6: Testere Piyasası Koruması
webhook_queue = asyncio.Queue()

ENTRY_ACTIONS = ("BUY",)
EXIT_ACTIONS = ("SELL", "CLOSE")


def _max_latency_ms() -> int:
    return int(getattr(settings, "webhook_max_latency_ms", 3000))


@router.get("/health")
async def health_check():
    return {
        "status": "ok",
        "service": "TradingView Webhook Gateway, Autonomous Risk Analyzer & 10-Skill AI Analyst",
        "trading_mode": settings.trading_mode,
        "risk_mode": settings.current_risk_mode,
        "max_risk_allowed": settings.max_risk_score_allowed,
        # Gerçek para riski taşıyan yönlendirme bayrağı gizli kalmasın:
        "crypto_live_override": settings.crypto_live_override,
        "alpaca_force_paper": settings.alpaca_force_paper,
    }

@router.get("/webhook")
async def webhook_info():
    return {
        "status": "active_and_ready",
        "message": "TradingView Webhook Uç Noktası Canlı ve Aktif!",
        "accepted_method": "POST"
    }


def _prune_trackers(now_ms: int):
    """Bellek sızıntısını önle: eski idempotency ve flood kayıtlarını temizle."""
    for k in [k for k, v in processed_signals.items() if now_ms - v > 300000]:
        processed_signals.pop(k, None)
    for k in [k for k, v in signal_flood_tracker.items()
              if now_ms - v.get("last_time", 0) > 600000 and now_ms > v.get("blocked_until", 0)]:
        signal_flood_tracker.pop(k, None)


@router.post("/webhook", dependencies=[Depends(verify_ip)])
async def webhook_receiver(signal: WebhookSignal, request: Request):
    client_ip = request.client.host if request.client else "127.0.0.1"
    if client_ip in settings.get_trusted_proxy_ips_list:
        client_ip = request.headers.get("X-Forwarded-For", client_ip).split(",")[0].strip()
    logger.info(
        f"Received webhook from {client_ip}: symbol={signal.symbol} "
        f"action={signal.action} timestamp_ms={signal.timestamp_ms}"
    )

    # 1. KİMLİK DOĞRULAMA ÖNCE (eskiden koruma modu ayrıntısı doğrulamadan önce sızıyordu)
    if settings.webhook_security_token:
        if not hmac.compare_digest(str(signal.security_token or ""), settings.webhook_security_token):
            logger.warning(f"❌ INVALID SECURITY TOKEN from {client_ip}")
            raise HTTPException(status_code=401, detail="Invalid security token")

    verify_passphrase(signal.passphrase)

    action = signal.action
    is_exit = action in EXIT_ACTIONS
    is_entry = action in ENTRY_ACTIONS

    # 2. HOLD = işlem yok
    if action == "HOLD":
        return {"status": "ignored", "reason": "HOLD sinyali: işlem yapılmadı."}

    # 3. SİSTEM KORUMA MODU (STATE RECONCILER) — yalnızca YENİ GİRİŞLERİ durdurur.
    # Koruma modunda bile mevcut pozisyonun KAPATILABİLMESİ gerekir.
    from services.market_feed.live_stream import live_trade_manager
    if is_entry and getattr(live_trade_manager, "is_paused", False):
        logger.warning(f"🛑 [WEBHOOK REDDEDİLDİ] Sistem Koruma Modunda. Gelen giriş sinyali yoksayıldı: {signal.symbol}")
        raise HTTPException(status_code=403, detail=f"Sistem Koruma Modunda (Pause): {getattr(live_trade_manager, 'pause_reason', '')}")

    current_time_ms = int(time.time() * 1000)
    _prune_trackers(current_time_ms)

    # 4. LATENCY (GECİKME) KONTROLÜ — yalnızca girişler. Geç gelen ÇIKIŞ yine de uygulanmalıdır
    # (pozisyonu açık bırakmak bayat bir girişi kaçırmaktan daha pahalıdır).
    if is_entry and signal.timestamp_ms:
        latency = current_time_ms - signal.timestamp_ms
        limit_ms = _max_latency_ms()
        if latency > limit_ms:
            logger.warning(f"⏳ STALE SIGNAL REJECTED: {signal.symbol} - Latency: {latency}ms")
            return JSONResponse(
                status_code=status.HTTP_406_NOT_ACCEPTABLE,
                content={"status": "REJECTED", "reason": f"Stale signal. Latency {latency}ms > {limit_ms}ms"}
            )
        if latency < -5000:
            logger.warning(f"⏳ FUTURE TIMESTAMP REJECTED: {signal.symbol} - Latency: {latency}ms (saat kayması?)")
            return JSONResponse(
                status_code=status.HTTP_406_NOT_ACCEPTABLE,
                content={"status": "REJECTED", "reason": f"Timestamp {-latency}ms ileride (saat kayması)."}
            )

    # ================================================================
    # 🛡️ Senaryo 6 - Anti-Flood Circuit Breaker (Testere Koruması) — SADECE GİRİŞLER
    # Aynı sembole 10 saniye içinde 3+ GİRİŞ sinyali gelirse 5 dakika kilitler.
    # (Eskiden çıkış sinyalleri de sayılıyordu: BUY, CLOSE, BUY ... sırasında CLOSE
    #  kilitlenip pozisyon açık kalabiliyordu.)
    # ================================================================
    # Tekrar (retry) kopyaları flood sayacını şişirip meşru girişi kilitlemesin: önce idempotency bak.
    _sid = (f"{signal.symbol}_{signal.timestamp_ms}_{action}" if signal.timestamp_ms
            else f"{signal.symbol}_{action}_{current_time_ms // 3000}")
    if is_entry and _sid in processed_signals:
        logger.warning(f"🪚 DUPLICATE SIGNAL REJECTED: {_sid} already processed!")
        return JSONResponse(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            content={"status": "REJECTED", "reason": "Duplicate signal (Idempotency active)."})

    if is_entry:
        tracker = signal_flood_tracker.get(signal.symbol, {"count": 0, "last_time": 0, "blocked_until": 0})
        if current_time_ms < tracker["blocked_until"]:
            logger.warning(f"🚨 [CIRCUIT BREAKER] {signal.symbol} için Whipsaw (Testere) veya Sinyal Seli tespit edildi. İşlem reddedildi!")
            return JSONResponse(status_code=429, content={"status": "REJECTED", "reason": "Circuit breaker active for this symbol."})

        if current_time_ms - tracker["last_time"] < 10000:
            tracker["count"] += 1
            if tracker["count"] >= 3:
                tracker["blocked_until"] = current_time_ms + (5 * 60 * 1000)  # 5 dk blok
                logger.error(f"⚡ [CIRCUIT BREAKER TRIPPED] {signal.symbol} için 10 saniyede 3+ giriş sinyali! Sembol 5 dk kilitlendi.")
                tracker["last_time"] = current_time_ms
                signal_flood_tracker[signal.symbol] = tracker
                return JSONResponse(status_code=429, content={"status": "REJECTED", "reason": "Signal flood detected. Symbol locked for 5m."})
        else:
            tracker["count"] = 1

        tracker["last_time"] = current_time_ms
        signal_flood_tracker[signal.symbol] = tracker

    # 5. IDEMPOTENCY & DEBOUNCE (TEKRAR KORUMASI)
    signal_id = (f"{signal.symbol}_{signal.timestamp_ms}_{action}" if signal.timestamp_ms
                 else f"{signal.symbol}_{action}_{current_time_ms // 3000}")

    if signal_id in processed_signals:
        logger.warning(f"🪚 DUPLICATE SIGNAL REJECTED: {signal_id} already processed!")
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content={"status": "REJECTED", "reason": "Duplicate signal (Idempotency active)."}
        )
    processed_signals[signal_id] = current_time_ms

    # 6. SPREAD GUARD (Bid-Ask Makası) — yalnızca girişler; PİYASAYA GÖRE AYRI LİMİT.
    # Çıkışlar asla makas yüzünden engellenmez.
    if is_entry:
        market = classify_market(signal.symbol)
        limit_pct = spread_limit_for(signal.symbol)
        # BIST yalnızca simülasyon: Alpaca makas kapısına takılıp simülasyon yoluna hiç ulaşmıyordu.
        # Senkron HTTP çağrısı event loop'u bloklamasın -> thread'de çalıştır.
        spread_pct = None if market == "BIST" else await asyncio.to_thread(alpaca_client.get_bid_ask_spread, signal.symbol)
        if market == "BIST":
            pass
        elif spread_pct is None:
            if market == "CRYPTO":
                # Alpaca kripto kotası Binance çiftleri için çoğu zaman yok. Uydurma bir değer
                # (eski kod 0.05 varsayıyordu) yerine korumanın atlandığı açıkça loglanır.
                logger.info(f"[SPREAD GUARD SKIP] {signal.symbol} için quote alınamadı (kripto); makas koruması atlandı.")
            else:
                processed_signals.pop(signal_id, None)   # WAIT: aynı sinyal tekrar denenebilsin
                logger.warning(f"[SPREAD GUARD ACTIVE] {signal.symbol} için quote alınamadı; işlem bekletildi.")
                return JSONResponse(status_code=status.HTTP_202_ACCEPTED, content={"status": "WAIT", "reason": "Spread quote unavailable"})
        elif spread_pct > limit_pct:
            processed_signals.pop(signal_id, None)       # WAIT: makas daralınca tekrar denenebilsin
            logger.warning(f"🛑 SPREAD GUARD ACTIVE: {signal.symbol} ({market}) spread {spread_pct:.3f}% > {limit_pct:.2f}%. WAIT.")
            return JSONResponse(
                status_code=status.HTTP_202_ACCEPTED,
                content={"status": "WAIT", "reason": f"High spread ({spread_pct:.3f}% > {limit_pct:.2f}%). Slippage risk prevented."}
            )

    # 7. NORMAL İŞLEM SÜRECİ
    result = await asyncio.to_thread(process_order, signal)
    return result
