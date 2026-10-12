import asyncio
import json
import websockets
from core.config import settings

async def test_alpaca_market_stream():
    uri = "wss://stream.data.alpaca.markets/v2/iex"
    print(f"Connecting to {uri}...")
    try:
        async with websockets.connect(uri) as ws:
            welcome = await ws.recv()
            print("Connected message:", welcome)

            auth_msg = {
                "action": "auth",
                "key": settings.alpaca_api_key,
                "secret": settings.alpaca_secret_key
            }
            await ws.send(json.dumps(auth_msg))
            auth_res = await ws.recv()
            print("Auth response:", auth_res)

            # Subscribe to trades and quotes for popular stocks
            sub_msg = {
                "action": "subscribe",
                "trades": ["AAPL", "NVDA", "MSFT", "TSLA", "REGN"],
                "quotes": ["AAPL", "NVDA", "MSFT", "TSLA", "REGN"]
            }
            await ws.send(json.dumps(sub_msg))
            sub_res = await ws.recv()
            print("Subscribe response:", sub_res)

            print("Listening for messages (5 seconds)...")
            end_time = asyncio.get_event_loop().time() + 5
            count = 0
            while asyncio.get_event_loop().time() < end_time and count < 10:
                try:
                    data = await asyncio.wait_for(ws.recv(), timeout=3.0)
                    print(f"Live Message #{count+1}:", data[:200])
                    count += 1
                except asyncio.TimeoutError:
                    print("Timeout waiting for message (market may be quiet in pre-market)")
                    break
    except Exception as e:
        print(f"Error: {e}")

if __name__ == "__main__":
    asyncio.run(test_alpaca_market_stream())
