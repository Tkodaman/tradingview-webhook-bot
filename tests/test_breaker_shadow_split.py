"""Zarar devre kesici: gölge (kâğıt) zararları genel sayaç/duraklamayı beslemez, gölge açılışı genel duraklamaya takılmaz (python tests/test_breaker_shadow_split.py)"""
import os, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"

import services.risk_engine.consecutive_loss_breaker as clb

# Canlı kayıp sigortası dosyasına dokunma: geçici dosya
_tmp = tempfile.mkdtemp()
clb.BREAKER_STATE_FILE = os.path.join(_tmp, "state.json")

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


class _NoRisk:
    @staticmethod
    def set_risk_mode(_m):
        pass


clb.settings = _NoRisk()

# 1) Gölge zararı genel sayaçları ve duraklamayı BESLEMEZ
b = clb.ConsecutiveLossBreaker()
for i in range(10):
    b.record_trade_result(f"S{i}USDT", -1.0, shadow=True)
ok("10 gölge zararı sonrası genel sayaçlar 0", b.daily_losses == 0 and b.consecutive_losses == 0, (b.daily_losses, b.consecutive_losses))
ok("10 gölge zararı sonrası genel duraklama yok", b.pause_until == 0 and not b.is_trading_paused()[0])

# 2) Gölge zararı sembol karantinasını besler (2 zarar -> karantina)
b.record_trade_result("AAAUSDT", -1.0, shadow=True)
b.record_trade_result("AAAUSDT", -1.0, shadow=True)
ok("2 gölge zararı sembolü karantinaya alır", b.is_trading_paused("AAAUSDT")[0])
ok("karantina ignore_global ile de geçerli (gölge açılışı)", b.is_trading_paused("AAAUSDT", ignore_global=True)[0])

# 3) Gölge KÂR genel ardışık sayacı sıfırlamaz
b.record_trade_result("REAL1", -1.0)
b.record_trade_result("REAL2", -1.0)
ok("2 gerçek zarar ardışık=2", b.consecutive_losses == 2)
b.record_trade_result("ZZZUSDT", 5.0, shadow=True)
ok("gölge kâr gerçek ardışık sayacı sıfırlamaz", b.consecutive_losses == 2, b.consecutive_losses)

# 4) Gerçek zararlar eskisi gibi duraklatır (günlük 5)
b2 = clb.ConsecutiveLossBreaker()
b2.daily_losses = 0; b2.consecutive_losses = 0; b2.pause_until = 0.0; b2.symbol_losses = {}; b2.symbol_blocks = {}
for i in range(5):
    b2.record_trade_result(f"R{i}", -1.0)
    if i < 4:
        b2.record_trade_result(f"W{i}", 1.0)  # ardışık sayacı sıfırla, günlük birikir
ok("5 gerçek zarar günlük bütçeyi doldurur", b2.daily_losses == 5, b2.daily_losses)
ok("gerçek işlem genel duraklamada", b2.is_trading_paused("XYZ")[0])

# 5) Gölge açılış sorgusu (ignore_global) genel duraklamaya takılmaz, gerçek sorgu takılır
ok("ignore_global=True genel duraklamayı yok sayar", not b2.is_trading_paused("XYZ", ignore_global=True)[0])
ok("ignore_global=False (varsayılan) genel duraklamayı uygular", b2.is_trading_paused("XYZ", ignore_global=False)[0])

print(f"\n{n} kontrol geçti")
