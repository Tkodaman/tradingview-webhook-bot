"""Global Binance aşama 1: TLS açık, borsa örnek alanı, ayrı örnek, salt okunur sağlık (python tests/test_global_binance_stage1.py)"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"

from services.broker import global_health as GH
from services.broker import binance_bridge as BB
from core.config import settings

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


src = open(BB.__file__, encoding="utf-8").read()
ok("TLS doğrulaması kapatılmıyor (verify=False yok)", '"verify": False' not in src and "verify=False" not in src)
ok("resmî olmayan tld='me' yok", "tld='me'" not in src)

captured = {}


class FakeClient:
    def __init__(self, key=None, secret=None, testnet=False, requests_params=None, **k):
        captured.setdefault("calls", []).append({"key": key, "testnet": testnet, "rp": requests_params})


BB.Client = FakeClient
settings.binance_global_api_key = "GK"
settings.binance_global_secret_key = "GS"
g = BB.BinanceBroker(paper=False, venue="GLOBAL")
ok("GLOBAL örneği TR değil ve kendi anahtarını kullanır", g.is_tr is False and g.api_key == "GK" and captured["calls"][0]["key"] == "GK")
ok("GLOBAL örneği testnet'e gitmez", captured["calls"][0]["testnet"] is False)
ok("istek parametresinde verify yok (varsayılan: doğrula)", "verify" not in (captured["calls"][0]["rp"] or {}))
ok("GLOBAL sembol biçimi USDT çifti", g._format_symbol("OPUSDT") == "OPUSDT" and g._format_symbol("OP") == "OPUSDT")
t = BB.BinanceBroker(paper=False, venue="TR")
ok("TR örneği TR çifti üretir (genel ayardan bağımsız)", t.is_tr and t._format_symbol("OPUSDT") == "OP_TRY")
settings.binance_global_api_key = ""
settings.binance_global_secret_key = ""

ok("anahtar yok: ANAHTAR_YOK, hazır değil", GH.assess(None, None, False, False)["state"] == "ANAHTAR_YOK")
ok("hesap okunamadı", GH.assess(None, None, True, False)["state"] == "HESAP_OKUNAMADI")
acct = {"canTrade": True, "canWithdraw": False, "balances": [{"asset": "USDT", "free": "250.5"}]}
good = {"ipRestrict": True, "enableWithdrawals": False, "enableSpotAndMarginTrading": True}
r = GH.assess(acct, good, True, True)
ok("doğru izinler: HAZIR + USDT okunur", r["ready"] and r["state"] == "HAZIR" and r["usdt_free"] == 250.5, r)
r = GH.assess(acct, dict(good, enableWithdrawals=True), True, True)
ok("çekim izni açık: SORUNLU", not r["ready"] and any("ÇEKİM" in i for i in r["issues"]), r)
r = GH.assess(acct, dict(good, ipRestrict=False, enableFutures=True), True, True)
ok("IP kısıtı yok / vadeli açık: uyarı (hazır kalır)", r["ready"] and len(r["warnings"]) == 2, r)
ok("işlem izni yok: SORUNLU", not GH.assess(dict(acct, canTrade=False), good, True, True)["ready"])
ok("aşama 1: yönlendirme yok yazılı", "YÖNLENDİRİLMEZ" in GH.assess(acct, good, True, True)["routing"])
print(f"\n{n} kontrol geçti.")
