"""Admin anlatıcısı + Darwin skor ölçeği (python tests/test_admin_narrator.py)"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"   # yerel .env canlı Postgres'e bağlı; test canlı DB'ye dokunmaz

from services.engine import admin_narrator as N

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


m = N.compose("RENDERUSDT", "YAKIN TAKİP", facts={"score": 4.76, "required": 5.0, "vol": 0.8, "xr": 1.1, "rsi": 61, "chg": 2.44},
              gate="Darwin duruşu (ATTACK)", reason="hacim eksik", need="hacim ≥ 1.0x (şimdi 0.80x)",
              now="yakın takipteyim", router={"tier": 1, "phase": "LATE_MOMENTUM", "rank": 46, "late": True, "podium": False},
              scenario={"scenario": "BOGA", "posture": "ATAK", "raw": "BULL"}, momentum_view=True)
for part in ("RENDERUSDT", "YAKIN TAKİP", "4.8", "baraj 5.0", "0.80x", "XR", "RSI", "+2.44", "tier 1", "LATE_MOMENTUM", "sıra 46",
             "geç kalınmış", "iki görüş çelişiyor", "BOGA / ATAK", "ham rejim BULL", "Darwin duruşu", "Ne değişirse girerim", "hacim ≥ 1.0x", "Şimdi: yakın takipteyim"):
    ok(f"mesajda: {part}", part in m, m)

m2 = N.compose("X", "BEKLİYORUM", facts={"score": None, "vol": "yok"}, router={}, scenario={})
ok("okunamayan alan yazılmaz (uydurma yok)", "skor" not in m2 and "hacim" not in m2 and "Canlı matris" not in m2 and "Piyasa:" not in m2, m2)
m3 = N.compose("Y", "GİRDİM", facts={"score": 9}, router={"tier": 3, "phase": "EARLY", "podium": True, "late": False}, momentum_view=True)
ok("GİRMİYORUM kırmızı, GİRDİM yeşil (GİR önekine aldanmaz)", "#f87171" in N.compose("P", "GİRMİYORUM", facts={}).split("</span>")[0]
   and "#4ade80" in N.compose("P", "GİRDİM (kâğıt)", facts={}).split("</span>")[0])
ok("görüşler uyumluysa çelişki denmez", "çelişiyor" not in m3 and "podyuma uygun" in m3, m3)


class _S:
    def __init__(self): self.msgs = []
    def add_throttled(self, title, sym, msg, level, cooldown_sec=0): self.msgs.append((title, sym, msg, level))


s = _S()
N.narrate(s, "T", "Z", "BEKLİYORUM", "CRYPTO", "INFO", facts={"score": 3}, router={"tier": 2, "phase": "P"}, scenario={"scenario": "AYI", "posture": "DEFANS"})
ok("narrate düşünce akışına yazar", len(s.msgs) == 1 and "AYI / DEFANS" in s.msgs[0][2])
N.narrate(None, "T", "Z", "X", "CRYPTO")
ok("akış yoksa/hata olursa sessiz geçer", True)

# ── Darwin skor ölçeği: süreksizlik yok (pusu bonuslu güçlü aday zayıftan önce elenmez)
from datetime import datetime, timezone, timedelta
from services.engine.darwin_evolution_engine import darwin_evolution_engine as DE
if not (2 <= (datetime.now(timezone.utc) + timedelta(hours=3)).hour < 5):          # gece kilidi penceresinde bu yol çalışmaz
    orig = DE.get_active_stance
    DE.get_active_stance = lambda: "ATTACK"
    try:
        weak = DE.evaluate_opportunity_safeguard("AAAUSDT", 19.0, 3.0, 1.2, 1.0)
        strong = DE.evaluate_opportunity_safeguard("BBBUSDT", 47.6, 3.0, 1.2, 1.0)
        ok("skor 47.6 (pusu bonuslu) 19'dan önce reddedilmez", strong[0] and weak[0], (weak[1], strong[1]))
        lo = DE.evaluate_opportunity_safeguard("CCCUSDT", 1.0, 3.0, 1.2, 1.0)
        ok("reddedilen mesaj ham ölçekte ve yalnız eksik şartı yazar", (not lo[0]) and "şimdi 1.0" in lo[1] and "hacim" not in lo[1] and lo[2].get("need"), lo)
        lv = DE.evaluate_opportunity_safeguard("DDDUSDT", 30.0, 0.1, 1.2, 1.0)
        ok("hacim eksikse yalnız hacim yazılır", (not lv[0]) and "hacim" in lv[1] and "skor" not in lv[1], lv)
    finally:
        DE.get_active_stance = orig

print(f"\n{n} test geçti")
