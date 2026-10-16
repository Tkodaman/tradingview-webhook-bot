"""NASDAQ seans dışı sıra dondurma (python tests/test_session_freeze.py)"""
import os, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"

from services.engine import session_freeze as S

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


tmp = tempfile.mkdtemp()
S.STATE_FILE = os.path.join(tmp, "nasdaq_rth_rank.json")
S._state.update(order=[], ts=0.0, loaded=False)
rows = lambda *syms: [{"symbol": s} for s in syms]

out = S.apply(rows("AAPL", "MSFT"), "PRE", now=1000)
ok("kayıt yokken seans öncesi: sıra korunur, etiket var, donmuş değil",
   [r["symbol"] for r in out] == ["AAPL", "MSFT"] and out[0]["session_label"] == "SEANS ÖNCESİ" and not out[0]["rank_frozen"])
out = S.apply(rows("NVDA", "AAPL", "MSFT"), "REGULAR", now=2000)
ok("düzenli seans: sıra olduğu gibi, etiket yok", [r["symbol"] for r in out] == ["NVDA", "AAPL", "MSFT"] and "session_label" not in out[0])
ok("düzenli seans sırası diske yazıldı", os.path.exists(S.STATE_FILE))
out = S.apply(rows("TINY", "MSFT", "AAPL", "NVDA"), "PRE", now=3000)   # seans öncesi hacmiyle TINY tepeye çıkmış
ok("seans öncesi: son düzenli sıra, yeni sembol sonda", [r["symbol"] for r in out] == ["NVDA", "AAPL", "MSFT", "TINY"],
   [r["symbol"] for r in out])
ok("donmuş ve etiketli", all(r["rank_frozen"] and r["session_label"] == "SEANS ÖNCESİ" for r in out))
ok("seans sonrası etiketi", S.apply(rows("AAPL"), "POST", now=3100)[0]["session_label"] == "SEANS SONRASI")
ok("kapalı etiketi", S.apply(rows("AAPL"), "CLOSED", now=3200)[0]["session_label"] == "SEANS KAPALI")
S._state.update(order=[], ts=0.0, loaded=False)                       # restart taklidi
out = S.apply(rows("TINY", "MSFT", "AAPL", "NVDA"), "PRE", now=4000)
ok("restart sonrası diskteki sıra geçerli", [r["symbol"] for r in out] == ["NVDA", "AAPL", "MSFT", "TINY"])
out = S.apply(rows("MSFT", "AAPL"), "REGULAR", now=5000)
ok("açılışta etiket kalkar", all(not r["rank_frozen"] and "session_label" not in r for r in out))
ok("saf dizme: bilinmeyenler girdi sırasıyla", [r["symbol"] for r in S.freeze_order(rows("Z", "B", "Y", "A"), ["A", "B"])] == ["A", "B", "Z", "Y"])
print(f"\n{n} kontrol geçti.")
