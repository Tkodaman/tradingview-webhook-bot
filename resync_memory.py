import asyncio
from services.broker.factory import get_broker
from services.market_feed.live_stream import live_trade_manager
from services.engine.ha_manager import ha_manager

def resync_brokers():
    print("Mevcut brokerlarla senkronizasyon baslatiliyor...")
    try:
        # Zorla Lider yap ki sync calsin
        ha_manager.is_leader = True
        print("Botun ana hafizasi (LiveTradeManager) uzerinden senkronizasyon tetikleniyor...")
        live_trade_manager.sync_with_broker()
        print("Senkronizasyon tamamlandi. Su anki hafiza durumu:")
        
        binance = get_broker("BINANCE")
        print("Binance Client:", type(binance.client))
        print("DEBUG API KEY:", binance.client.api_key[:10], "SECRET:", binance.client.secret_key[:10])
        debug_resp = binance.client._sign_and_request("GET", "/open/v1/account/spot")
        print("DEBUG FULL RESP:", debug_resp.get("code"), debug_resp.get("msg"), "DATA KEYS:", list(debug_resp.get("data", {}).keys()) if isinstance(debug_resp.get("data"), dict) else type(debug_resp.get("data")))
        if isinstance(debug_resp.get("data"), dict):
            bals = debug_resp.get("data", {}).get("accountAssets", []) or debug_resp.get("data", {}).get("balances", [])
            print("TOTAL BALANCES COUNT:", len(bals))
            for b in bals:
                if float(b.get("free", 0)) > 0 or float(b.get("locked", 0)) > 0:
                    print("NON ZERO BAL:", b)
        b_pos = binance.get_open_positions()
        print("Binance get_open_positions:", b_pos)
        print("Binance account balance:", binance.get_account_balance())

        count = 0
        for p in live_trade_manager.positions.values():
            if p.status in ["OPEN", "PENDING_BROKER"]:
                print(f"[{p.market}] {p.symbol}: {p.status} (Entry: {p.entry_price}, Qty: {p.quantity})")
                count += 1
        print(f"Toplam Aktif Pozisyon: {count}")
                
    except Exception as e:
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    resync_brokers()
