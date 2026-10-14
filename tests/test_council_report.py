"""Konsey 2 saatlik Telegram raporu testi (python tests/test_council_report.py)."""
import os, sys, time, tempfile, asyncio
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from services.engine.council_telegram_report import CouncilTelegramReporter, TRT
from services.engine import rank_bridge as RB
from services.engine.fair_rank import is_toxic_crypto_symbol as tox
from datetime import datetime

n = 0
def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1; print("  ✓", name)

tmp = tempfile.mkdtemp()
now = time.time()

class FakeArena:
    import threading
    _lock = threading.RLock()
    def __init__(self, closed, opened): self.closed_picks, self.open_picks = closed, opened
    def _regime(self): return {"regime": "STABLE_TREND", "stance": "NEUTRAL"}
    def accuracy_report(self):
        return {"overall": {"n": 4, "hit_rate_pct": 50.0, "avg_net_pct": 0.4, "avg_alpha_pct": 0.1},
                "by_group": {"CRYPTO": {"n": 4, "hit_rate_pct": 50.0}}, "by_rank": {}, "muazzam_only": {"n": 0},
                "evolutions": 2, "genes": {}}

closed = [{"symbol": "AAA", "group": "CRYPTO", "win": True, "net_pct": 1.5, "alpha_pct": 0.5, "outcome": "TP", "closed_ts": now - 600, "learn": True},
          {"symbol": "BBB", "group": "CRYPTO", "win": False, "net_pct": -1.0, "alpha_pct": -0.2, "outcome": "SL", "closed_ts": now - 900, "learn": True},
          {"symbol": "OLD", "group": "CRYPTO", "win": True, "net_pct": 9.0, "alpha_pct": 1, "outcome": "TP", "closed_ts": now - 9999, "learn": True}]
opened = [{"symbol": "CCC", "group": "CRYPTO", "entry": 100.0, "rank": 1}]
ticks = {"CCC": {"symbol": "CCC", "price": 101.0, "market": "CRYPTO", "xray_ratio": 1.2}}
RB.clear()
RB.publish([{"symbol": "SPR", "market": "CRYPTO", "tier": 4, "podium_eligible": True, "momentum_phase": "COILED_SPRING",
             "runway_pct": 5.0, "rank_index": 1, "confidence_score": 80, "decision_gate": "ALLOW_ENTRY"},
            {"symbol": "RISEN", "market": "CRYPTO", "tier": 1, "podium_eligible": False, "rank_index": 2, "decision_gate": "ALLOW_ENTRY"}], now=now)

sent = []
r = CouncilTelegramReporter(tmp)
r.arena = FakeArena(closed, opened); r.ticks_fn = lambda: dict(ticks, SPR={"symbol": "SPR", "price": 1, "change_pct": 0.3})
r.send_fn = lambda t: sent.append(t) or True
res = r.send_report(now)
txt = res["text"]
ok("rapor gönderildi", res["sent"] and sent)
ok("yalnız son 2 saatin sonuçları (OLD hariç)", "2 sonuç" in txt and "OLD" not in txt, txt)
ok("erken tespit adayı listelenir, yükselmiş değil", "SPR" in txt and "RISEN" not in txt)
ok("açık izlenen canlı fiyatla", "Açık izlenen: 1" in txt and "1 artıda" in txt)
ok("changelog bölümü", "Yapılan düzeltmeler" in txt)
ok("sayaç + önceki isabet kaydı", r.state["count"] == 1 and r.state["prev"]["hit"] == 50.0)
ok("2. rapor önceki rapora göre delta", "önceki rapora göre +0.0" in r.build(now), r.build(now)[:50])

# veri yokken uydurma yok
r2 = CouncilTelegramReporter(tempfile.mkdtemp()); r2.arena = FakeArena([], []); r2.ticks_fn = lambda: {}
RB.clear()
t2 = r2.build(now)
ok("veri yoksa dürüst mesaj", "kapanan seçim yok" in t2 and "taze değil" in t2)
ok("uydurma haber/tweet/skor yok", not any(w in t2 for w in ("Faiz İndirim Döngüsü", "Blackwell", "ASELSAN", "Duygu Skoru")))

# bölme
long = "\n".join(["x" * 100] * 80)
ok("uzun metin 4096 altı parçalara bölünür", all(len(p) < 4096 for p in r.split(long)) and len(r.split(long)) > 1)

# zamanlama
d = lambda h, m=0: datetime(2026, 10, 14, h, m, tzinfo=TRT).timestamp()
ok("slot çift saate hizalı", r.slot_for(d(21, 30)) == r.slot_for(d(20, 1)) != r.slot_for(d(22, 0)))
r3 = CouncilTelegramReporter(tempfile.mkdtemp())
r3.state["last_sent_slot"] = r3.slot_for(d(20, 5))
ok("aynı slotta ikinci gönderim yok", not r3.due(d(21, 59)) and r3.due(d(22, 0)))

# gönderim başarısızsa slot mühürlenmez (run_loop)
async def loop_once(rep):
    t = asyncio.create_task(rep.run_loop(poll_seconds=0.05, warmup_seconds=0))
    await asyncio.sleep(0.4); t.cancel()
RB.publish([], now=now)
r4 = CouncilTelegramReporter(tempfile.mkdtemp()); r4.arena = FakeArena([], []); r4.ticks_fn = lambda: {}
calls = []; r4.send_fn = lambda t: calls.append(1) and False
asyncio.run(loop_once(r4))
ok("başarısız gönderimde yeniden dener, slot mühürlenmez", len(calls) >= 2 and r4.state["last_sent_slot"] == "")
r5 = CouncilTelegramReporter(tempfile.mkdtemp()); r5.arena = FakeArena([], []); r5.ticks_fn = lambda: {}
calls5 = []; r5.send_fn = lambda t: calls5.append(1) or True
asyncio.run(loop_once(r5))
ok("başarılıysa slot başına tek rapor", len(calls5) == 1 and r5.state["last_sent_slot"] != "", str(calls5))

# toksik filtre: sabit/sentetik USD
ok("RWUSDUSDT toksik", tox("RWUSDUSDT", "CRYPTO"))
ok("USD1USDT toksik", tox("USD1USDT", "CRYPTO"))
ok("BTCUSDT/SUIUSDT/PENDLEUSDT meşru", not any(tox(s, "CRYPTO") for s in ("BTCUSDT", "SUIUSDT", "PENDLEUSDT", "BCHUSDT")))
ok("NASDAQ sembolü etkilenmez", not tox("USD", "NASDAQ"))
print(f"\nTAMAM: {n} kontrol geçti")
