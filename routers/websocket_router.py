import asyncio
import json
import time
from datetime import datetime, timezone
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from typing import List
from services.market_feed.live_stream import LiveTradeManager
from services.intelligence.active_trade_reporter import active_trade_reporter

# Bot baslangic zamani (uptime hesabi icin)
_BOT_START_TIME = time.time()

router = APIRouter(prefix="/ws", tags=["websocket"])

class ConnectionManager:
    def __init__(self):
        self.active_connections: List[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)

    async def broadcast(self, message: dict):
        dead_connections = []
        for connection in self.active_connections:
            try:
                await connection.send_json(message)
            except Exception:
                dead_connections.append(connection)
                
        for connection in dead_connections:
            self.active_connections.remove(connection)

manager = ConnectionManager()

# Background task to send live updates
async def live_data_broadcaster(live_trade_manager: LiveTradeManager):
    from datetime import datetime as _dt, timezone as _tz
    from core.config import settings
    last_multiplier = None
    while True:
        try:
            if manager.active_connections:
                from services.engine.ha_manager import ha_manager
                if not ha_manager.is_leader:
                    live_trade_manager.load_state()
                    
                # UI shouldn't fetch, just use the data fetched by auto_runner.py to keep it extremely fast
                prices = await asyncio.to_thread(live_trade_manager.get_live_prices, fetch_new=False)
                
                # Check Supervisor Agent Risk Profile
                try:
                    from services.engine.supervisor_agent import supervisor_agent
                    current_mult = supervisor_agent.calculate_dynamic_budget_multiplier(prices)
                    if current_mult != last_multiplier:
                        last_multiplier = current_mult
                        await manager.broadcast({
                            "type": "RISK_UPDATE",
                            "multiplier": current_mult
                        })
                except Exception:
                    pass
                # Varsayılan (Simülasyon Modu veya Alpaca kapalıysa)
                effective_balance = live_trade_manager.account_balance
                real_available_cash = live_trade_manager.available_cash
                
                # Dashboard'a gönderilecek pozisyon listesi
                # [BLINK FIX] position_router önbelleğinde broker'dan gelen pozisyonlar varsa onu kullan,
                # böylece WebSocket yayını ile REST API (/api/positions/active) %100 senkronize olur.
                try:
                    from routers.position_router import _pos_cache
                    cached_data = _pos_cache.get("data")
                    if cached_data and "active_positions" in cached_data and cached_data["active_positions"]:
                        positions_for_dashboard = cached_data["active_positions"]
                    else:
                        positions_for_dashboard = [
                            p.model_dump() for p in live_trade_manager.positions.values() if p.status in ["OPEN", "SHADOW_OPEN"]
                        ]
                except Exception:
                    positions_for_dashboard = [
                        p.model_dump() for p in live_trade_manager.positions.values() if p.status in ["OPEN", "SHADOW_OPEN"]
                    ]

                # [BinanceTR & TRY Entegrasyonu]: WebSocket üzerinden giden tüm açık pozisyonlarda 
                # BinanceTR / TRY para birimi ve broker etiketlerinin %100 eksiksiz ve tutarlı olmasını garanti et
                for pos_item in positions_for_dashboard:
                    sym_u = str(pos_item.get("symbol", "")).upper()
                    mkt_u = str(pos_item.get("market", "")).upper()
                    id_l = str(pos_item.get("id", "")).lower()
                    b_u = str(pos_item.get("broker", "")).upper()
                    is_try_pair = sym_u.endswith("TRY") or "_TRY" in sym_u
                    is_usdt_pair = sym_u.endswith("USDT") or sym_u.endswith("USD") or "USDT" in sym_u

                    is_btr = False
                    if not is_usdt_pair:
                        if (
                            pos_item.get("is_binance_tr") is True or
                            "BINANCETR" in b_u or "BINANCE_TR" in b_u or
                            is_try_pair or
                            "binance_tr" in id_l or
                            (getattr(settings, "binance_is_tr", False) and is_try_pair)
                        ):
                            is_btr = True

                    if is_btr:
                        pos_item["is_binance_tr"] = True
                        pos_item["broker"] = "BinanceTR"
                        pos_item["broker_badge"] = "🇹🇷 BinanceTR"
                        pos_item["currency"] = "TRY"
                        pos_item["currency_symbol"] = "₺"
                    else:
                        pos_item["is_binance_tr"] = False
                        if not pos_item.get("broker") or pos_item.get("broker") == "BinanceTR":
                            pos_item["broker"] = "BINANCE" if mkt_u == "CRYPTO" else "ALPACA"
                        if not pos_item.get("broker_badge") or "BinanceTR" in str(pos_item.get("broker_badge", "")):
                            pos_item["broker_badge"] = "🪙 Binance" if mkt_u == "CRYPTO" else "🦙 Alpaca"
                        pos_item["currency"] = "USD"
                        pos_item["currency_symbol"] = "$"



                # Bot uptime hesapla
                elapsed = int(time.time() - _BOT_START_TIME)
                h = elapsed // 3600
                m = (elapsed % 3600) // 60
                s = elapsed % 60
                bot_uptime_str = f"{h:02d}:{m:02d}:{s:02d}"
                last_scan_str = _dt.now(_tz.utc).strftime("%H:%M:%S")

                total_open_comm = sum(p.commission_fees for p in live_trade_manager.positions.values() if p.status == "OPEN")
                crypto_realized = sum(float(t.get("net_pnl", 0.0) or 0.0) for t in live_trade_manager.trade_history if t.get("market") == "CRYPTO" and t.get("reason") not in ["CLOSED_OFFLINE_SYNC", "SIMULATION_CLOSE"])
                crypto_comm = sum(float(t.get("alpaca_commission", 0.0) or 0.0) for t in live_trade_manager.trade_history if t.get("market") == "CRYPTO" and t.get("reason") not in ["CLOSED_OFFLINE_SYNC", "SIMULATION_CLOSE"])
                alpaca_comm = sum(float(t.get("alpaca_commission", 0.0) or 0.0) for t in live_trade_manager.trade_history if t.get("market") != "CRYPTO" and t.get("reason") not in ["CLOSED_OFFLINE_SYNC", "SIMULATION_CLOSE"])
                from core.config import settings
                binance_budget_limit = float(getattr(settings, "crypto_paper_budget", 1600.0)) + crypto_realized - crypto_comm
                crypto_invested = sum(float(p.get("nominal_value", 0.0) or 0.0) for p in positions_for_dashboard
                                      if p.get("status", "OPEN") == "OPEN" and (p.get("market") == "CRYPTO" or (p.get("symbol", "").endswith("USDT"))))
                binance_cash = max(0.0, round(binance_budget_limit - crypto_invested, 2))

                try:
                    from services.engine.ha_manager import ha_manager
                    leader_status = ha_manager.is_leader
                except Exception:
                    leader_status = False

                # Broker ve Data bağlantı durumları (Dashboard 🟢/🔴 Simülasyonu)
                from core.config import settings
                is_alpaca_healthy = False
                try:
                    from services.broker.factory import get_broker
                    alp_b = get_broker("ALPACA", paper=(settings.trading_mode != "LIVE"))
                    if alp_b and getattr(alp_b, "api", None):
                        is_alpaca_healthy = True
                except Exception:
                    pass
                
                # Binance TradingViewScanner ve ping durumlarına bakılarak basit sağlık durumu (Veri akıyorsa sağlıklı)
                is_binance_healthy = len(prices) > 0

                summary = {
                    "account_balance": round(effective_balance, 2),
                    "available_cash": round(real_available_cash, 2),
                    "total_commissions_paid": round(alpaca_comm, 2),
                    "alpaca_commission": round(alpaca_comm, 2),
                    "binance_commission": round(crypto_comm, 2),
                    "binance_cash": round(binance_cash, 2),
                    "binance_budget_limit": round(binance_budget_limit, 2),
                    "binance_paper_max": int(settings.paper_crypto_max_positions),
                    "binance_tr_max": int(settings.tr_live_max_positions),
                    "active_positions": positions_for_dashboard,
                    "bot_uptime": bot_uptime_str,
                    "last_scan": last_scan_str,
                    "is_leader": leader_status,
                    "api_health": {
                        "binance": is_binance_healthy,
                        "alpaca": is_alpaca_healthy
                    }
                }
                
                payload = {
                    "type": "LIVE_MARKET",
                    "data": {
                        "live_prices": prices,
                        "summary": summary,
                        "trading_mode": settings.trading_mode,
                        "active_reports": active_trade_reporter.get_latest_reports()
                    }
                }
                await manager.broadcast(payload)
        except Exception as e:
            from core.logger import logger
            logger.error(f"Broadcaster error: {e}")
        
        await asyncio.sleep(0.8)  # 0.8 saniyelik ultra akıcı, CPU ve I/O dostu yayın periyodu

@router.websocket("/live")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            data = await websocket.receive_text()
            if data == "PING":
                await websocket.send_text("PONG")
    except WebSocketDisconnect:
        manager.disconnect(websocket)
