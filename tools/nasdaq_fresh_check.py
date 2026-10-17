"""NASDAQ taze göstergeleri TradingView ile yan yana ölç (VPS'te çalıştır): python tools/nasdaq_fresh_check.py
Son oturumun mumlarıyla hesaplanan 15/60 dk RSI/MACD/EMA, TradingView tarayıcısındaki değerle karşılaştırılır (hesap/TV)."""
import sys, json, httpx
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.config import settings
from services.data_ingestion import nasdaq_fresh as NF
H = {"APCA-API-KEY-ID": settings.alpaca_api_key.strip(), "APCA-API-SECRET-KEY": settings.alpaca_secret_key.strip()}
syms = ["AAPL", "NVDA", "MSFT", "AMD", "TSLA", "META"]
ET = ZoneInfo("America/New_York")

def fetch(tf, days):
    out = {s: [] for s in syms}; tok = None
    while True:
        p = {"symbols": ",".join(syms), "timeframe": tf, "start": (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "limit": 10000, "feed": "iex", "adjustment": "raw"}
        if tok: p["page_token"] = tok
        r = httpx.get("https://data.alpaca.markets/v2/stocks/bars", params=p, headers=H, timeout=25).json()
        for s, bl in (r.get("bars") or {}).items():
            for b in bl:
                t = int(datetime.fromisoformat(b["t"].replace("Z", "+00:00")).timestamp())
                out[s].append({"t": t, "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"], "v": b["v"]})
        tok = r.get("next_page_token")
        if not tok: break
    return out

def regular(bars):
    keep = []
    for b in bars:
        e = datetime.fromtimestamp(b["t"], ET); m = e.hour * 60 + e.minute
        if 570 <= m < 960: keep.append(b)
    return keep

b15, b60 = fetch("15Min", 20), fetch("1Hour", 45)
cols = ["close", "RSI|15", "MACD.macd|15", "MACD.signal|15", "EMA20|15", "EMA50|15", "ATR|15", "RSI|60", "MACD.macd|60", "MACD.signal|60", "EMA20|60", "EMA50|60", "ATR|60"]
r = httpx.post("https://scanner.tradingview.com/america/scan", json={"symbols": {"tickers": ["NASDAQ:" + s for s in syms]}, "columns": cols}, timeout=20).json()
tv = {x["s"].split(":")[1]: dict(zip(cols, x["d"])) for x in r["data"]}
for s in syms:
    print("==", s, "bars15", len(b15[s]), "reg15", len(regular(b15[s])), "bars60", len(b60[s]), "last15", datetime.fromtimestamp(b15[s][-1]["t"], ET).strftime("%a %H:%M") if b15[s] else None)
    r15 = regular(b15[s])
    h60 = NF.resample(r15, 60, offset_s=1800)
    for label, bars, mins, k in (("15", b15[s], 15, "15"), ("60", h60, 60, "60")):
        for mode, bb in (("hepsi", bars), ("ana", regular(bars))):
            L = NF.layer(bb, mins, now=bb[-1]["t"] + mins * 60) if bb else None
            if not L: print(" ", label, mode, "katman yok"); continue
            t = tv[s]
            print(" ", label, mode, "RSI %.1f/%.1f MACD %.3f/%.3f SIG %.3f/%.3f EMA20 %.2f/%.2f EMA50 %.2f/%.2f ATR %.3f/%.3f" % (
                L["rsi"], t["RSI|" + k], L["macd"], t["MACD.macd|" + k], L["signal"], t["MACD.signal|" + k], L["ema20"], t["EMA20|" + k], L["ema50"], t["EMA50|" + k], L["atr"], t["ATR|" + k]))
