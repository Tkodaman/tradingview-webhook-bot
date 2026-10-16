"""TRY çiftlerinde USDT ikizinden ATR (python tests/test_twin_atr.py)"""
import os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"   # yerel .env canlı Postgres'e bağlı; test canlı DB'ye dokunmaz

from services.market_feed.live_stream import live_trade_manager as m

m.market_prices["OPUSDT"] = {"atr_pct": 1.8, "last_updated_ts": time.time()}
m.market_prices["OLDUSDT"] = {"atr_pct": 2.0, "last_updated_ts": time.time() - 3600}
m.market_prices["ZEROUSDT"] = {"atr_pct": 0.0, "last_updated_ts": time.time()}
assert m._twin_atr_pct("OP_TRY") == 1.8, "taze ikiz ATR alınır"
assert m._twin_atr_pct("OPTRY") == 1.8, "alt çizgisiz TRY sembolü de eşlenir"
assert m._twin_atr_pct("OLD_TRY") is None, "bayat (>10 dk) ikiz kullanılmaz"
assert m._twin_atr_pct("ZERO_TRY") is None, "sıfır ATR uydurma sayılmaz"
assert m._twin_atr_pct("NONE_TRY") is None, "ikiz yoksa None"
print("5 test geçti")
