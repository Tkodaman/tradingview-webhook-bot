"""X-Ray (taker) beslemesi: SADECE gerçek veri — python tests/test_xray_feed.py"""
import asyncio, json, logging, os, sys, tempfile, time, types
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
lg = types.ModuleType("core.logger"); lg.logger = logging.getLogger("t"); sys.modules["core.logger"] = lg
from services.data_ingestion import xray_feed as XF

PASS = 0
def ok(n, c, x=""):
    global PASS
    assert c, f"FAIL: {n} {x}"; PASS += 1; print(f"  [OK] {n}")

NOW = 1_800_000_000.0
d = tempfile.mkdtemp(); path = os.path.join(d, "c.json")
def write(rows): json.dump(rows, open(path, "w")); XF.reset_memo()
row = lambda **k: {"xray_ratio": 1.4, "taker_buy": 700000.0, "taker_sell": 500000.0, "ts": NOW - 5, "window_min": 45, **k}

print("— S1 yalnız gerçek ve taze veri")
write({"SOLUSDT": row()})
r = XF.get_xray("SOLUSDT", path, NOW)
ok("taze satır döner", r and r["ratio"] == 1.4 and r["source"] == "BINANCE_TAKER" and r["age_s"] == 5.0 and r["window_min"] == 45)
ok("önek/küçük harf", XF.get_xray("binance:solusdt", path, NOW) is not None)
ok("olmayan sembol -> None (nötr 1.0 UYDURULMAZ)", XF.get_xray("XRPUSDT", path, NOW) is None)
write({"SOLUSDT": row(ts=NOW - 130)})
ok("120 sn'den eski -> None", XF.get_xray("SOLUSDT", path, NOW) is None)
write({"A": row(xray_ratio=-1.0), "B": row(xray_ratio=0.0), "C": row(taker_buy=0.0, taker_sell=0.0), "D": {"xray_ratio": 1.2}, "E": "x"})
ok("-1/0 sentinel, hacimsiz, eksik alan, bozuk satır -> None", all(XF.get_xray(s, path, NOW) is None for s in "ABCDE"))
ok("dosya yok -> None", XF.get_xray("SOLUSDT", os.path.join(d, "yok.json"), NOW) is None)
open(path, "w").write("{bozuk"); XF.reset_memo()
ok("bozuk JSON -> None (çökme yok)", XF.get_xray("SOLUSDT", path, NOW) is None)
write({"SOLUSDT": row()})
a = XF.load_cache(path, NOW); json.dump({}, open(path, "w"))
ok("3 sn bellek önbelleği (sembol başına dosya okuması yok)", XF.load_cache(path, NOW + 1) is a and XF.load_cache(path, NOW + 4) == {})

print("— S2 daemon: alfabetik kesme ve sahte 9.99")
ws = types.ModuleType("websockets"); sys.modules["websockets"] = ws
uni = types.ModuleType("services.data_ingestion.asset_universe_manager")
class _AUM:
    master_crypto_universe = [f"BINANCE:{s}USDT" for s in ["ZEC", "SOL", "SUI", "XRP", "BTC"] + [f"A{i:03d}" for i in range(260)]]
    def _refresh_dynamic_binance_universe(self): pass
    def _is_meme_or_junk(self, s): return False
uni.asset_universe_manager = _AUM(); sys.modules["services.data_ingestion.asset_universe_manager"] = uni
from services.data_ingestion import wss_xray_daemon as DM

seen = {}
class _Stop(BaseException): pass
def fake_connect(url):
    seen["url"] = url; raise RuntimeError("bağlantı yok")
async def fake_sleep(_): raise _Stop()
ws.connect = fake_connect
real_sleep = asyncio.sleep; DM.asyncio.sleep = fake_sleep
try:
    asyncio.run(DM.binance_xray_stream())
except _Stop:
    pass
DM.asyncio.sleep = real_sleep
streams = [x.split("@")[0] for x in seen["url"].split("streams=")[1].split("/")]
ok("en fazla 200 akış", len(streams) == 200)
ok("evren sırası korunur (alfabetik değil): ilk ZEC, sonra SOL", streams[0] == "zecusdt" and streams[1] == "solusdt", str(streams[:3]))
ok("alfabetik kesmede düşen SOL/SUI/XRP artık dinleniyor", {"solusdt", "suiusdt", "xrpusdt"} <= set(streams))

DM.CACHE_FILE = os.path.join(d, "dump.json")
DM.xray_data.clear()
t = time.time()
CUR = int(t * 1000) - 10 * 60_000        # canlı mum 10 dk önce başladı (R8: pencere/bitişiklik doğrulaması için gerekli)
DM.xray_data["BUYONLYUSDT"].update(taker_buy=1000.0, total=1000.0, last_update=t, current_kline_t=CUR)
DM.xray_data["ZEROUSDT"].update(taker_buy=0.0, total=0.0, last_update=t, current_kline_t=CUR)
DM.xray_data["NORMALUSDT"].update(taker_buy=600.0, total=1000.0, last_update=t, current_kline_t=CUR,
                                   kline_history=[{"taker_buy": 300.0, "total": 500.0, "t": CUR - 900_000}])
DM.xray_data["OLDUSDT"].update(taker_buy=600.0, total=1000.0, last_update=t - 400, current_kline_t=CUR)
DM._dump_to_cache()
out = json.load(open(DM.CACHE_FILE))
ok("toplam hacmi 0 olan yazılmaz (uydurma oran yok)", "ZEROUSDT" not in out)
ok("5 dk'dır güncellenmeyen yazılmaz", "OLDUSDT" not in out)
ok("tek taraflı alım üst sınırlı ve 'capped' işaretli", out["BUYONLYUSDT"]["xray_ratio"] == 9.99 and out["BUYONLYUSDT"]["capped"] is True)
n = out["NORMALUSDT"]
ok("pencere (15 dk bitişik mum + 10 dk canlı) gerçek oran: (300+600)/(200+400)=1.5", abs(n["xray_raw"] - 1.5) < 1e-9 and n["window_min"] == 25 and n["capped"] is False, str(n))
ok("atomik yazım: tmp dosya kalmadı", not os.path.exists(DM.CACHE_FILE + ".tmp"))

print("— S3 istemci kaynağında sahte nötr yok")
src = open(os.path.join(ROOT, "services", "data_ingestion", "tradingview_live_client.py"), encoding="utf-8").read()
ok("nötr 1.0 uydurma ve -1.0 varsayılanı kaldırıldı", "self._xray_ratios[clean_sym] = 1.0" not in src and "_xray_ratios.get(clean_sym, -1.0)" not in src)
ok("xray_feed kullanılıyor ve kaynak/yaş taşınıyor", "get_xray(clean_sym)" in src and '"xray_age_s"' in src and '"xray_source"' in src)
print(f"\nTAMAM: {PASS} kontrol geçti")
