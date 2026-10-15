"""Haftalık MTF doğrulama zamanlayıcısı (Salı 13:30 TSİ): zamanlama, sapma uyarısı, rapor, hata yolları (python tests/test_weekly_research.py)"""
import asyncio, os, sys, tempfile
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


from services.engine import weekly_research as W
from services.engine.mtf_evidence import MEASURED

TSI = ZoneInfo("Europe/Istanbul")
T = lambda s: datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=TSI)
U = lambda s: datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)

# 2026-10-13 = Salı
ok("2026-10-13 gerçekten Salı", T("2026-10-13 12:00").weekday() == 1)
w = W.WeeklyResearch(tempfile.mkdtemp())
ok("Salı 13:29: henüz değil", not w.due(T("2026-10-13 13:29")))
ok("Salı 13:30: çalışır", w.due(T("2026-10-13 13:30")))
ok("Salı 18:00: bot geç açıldıysa aynı gün yakalar", w.due(T("2026-10-13 18:00")))
ok("Pazartesi 13:30: değil", not w.due(T("2026-10-12 13:30")))
ok("Çarşamba 13:30: değil (kaçırılan hafta sonraki Salı'ya kalır)", not w.due(T("2026-10-14 13:30")))
ok("UTC 10:30 = TSİ 13:30 (saat dilimi dönüşümü)", w.due(U("2026-10-13 10:30")) and not w.due(U("2026-10-13 10:29")))
ok("yaz/kış saati: TSİ sabit UTC+3 (13:30 = 10:30 UTC), Kasım'da da", w.due(U("2026-11-03 10:30")) and not w.due(U("2026-11-03 10:29")))
w.state["last_week"] = W.week_key(T("2026-10-13 13:30"))
ok("aynı hafta ikinci kez çalışmaz", not w.due(T("2026-10-13 16:00")))
ok("ertesi hafta Salı yeniden çalışır", w.due(T("2026-10-20 13:30")))
w2 = W.WeeklyResearch(tempfile.mkdtemp()); w2.running = True
ok("çalışırken tekrar başlamaz", not w2.due(T("2026-10-13 14:00")))
ok("hafta anahtarı yıl sınırında ISO", W.week_key(T("2026-12-31 12:00")) == "2026-W53" and W.week_key(T("2027-01-04 12:00")) == "2027-W01")
ok("sonraki çalışma: Salı 14:00 -> haftaya Salı 13:30", W.next_run(T("2026-10-13 14:00")) == T("2026-10-20 13:30"))
ok("sonraki çalışma: Pazartesi -> ertesi gün 13:30", W.next_run(T("2026-10-12 09:00")) == T("2026-10-13 13:30"))
ok("sonraki çalışma: tam 13:30'da -> haftaya", W.next_run(T("2026-10-13 13:30")) == T("2026-10-20 13:30"))
ok("sonraki çalışma: Cuma -> sonraki Salı", W.next_run(T("2026-10-16 08:00")) == T("2026-10-20 13:30"))

# ── sapma değerlendirmesi
def summ(l4=1.72, ci=(1.5, 1.96), l1=1.94, h1=1.57, h2=1.9, ic_cur=-0.01, ic_lay=0.02, ic_ada=0.03):
    return {"universe": {"trigger": {"obs": 39000}}, "trigger": {"with_floor_4h": {"lift": l4, "ci95": list(ci)}, "with_floor_1h": {"lift": l1, "ci95": [1.68, 2.2]},
            "first_half_4h": {"lift": h1}, "second_half_4h": {"lift": h2}},
            "walkforward_4h": {"cur": {"ic": ic_cur, "event_lift_top10": 0.76}, "prior": {"ic": ic_lay, "event_lift_top10": 1.1}, "adapt": {"ic": ic_ada}},
            "xr_extreme_bucket_24h": [{"range": "[1.6,100)", "mean": 0.1, "up_pct": 44.5}]}
d = W.evaluate_drift(summ(), MEASURED, None)
ok("sağlıklı sonuç: uyarı yok", d["warnings"] == [] and d["metrics"]["lift_4h"] == 1.72)
d = W.evaluate_drift(summ(l4=1.1, ci=(0.8, 1.4)), MEASURED, None)
ok("GA alt sınırı <= 1.0: 'tetik artık anlamlı değil' uyarısı", any("ANLAMLI DEĞİL" in x for x in d["warnings"]))
d = W.evaluate_drift(summ(l4=1.25, ci=(1.1, 1.4)), MEASURED, None)
ok("ölçülen lift'ten >%25 sapma uyarısı", any("saptı" in x for x in d["warnings"]), str(d))
d = W.evaluate_drift(summ(h1=1.0, h2=2.2), MEASURED, None)
ok("zaman kararlılığı zayıf (yarı örnek < 1.1) uyarısı", any("kararlılığı" in x for x in d["warnings"]))
d = W.evaluate_drift(summ(ic_cur=0.03, ic_lay=0.01), MEASURED, None)
ok("katmanlı (ön bilgi) skor eskiden iyi değilse uyarı", any("Katmanlı (ön bilgi) skor artık" in x for x in d["warnings"]))
d = W.evaluate_drift(summ(ic_ada=-0.05), MEASURED, None)
ok("uyarlanan ağırlıklar eskiden iyi değilse uyarı", any("Uyarlanan ağırlıklar" in x for x in d["warnings"]))
d = W.evaluate_drift({k: v for k, v in summ().items() if k != "walkforward_4h"}, MEASURED, None)
ok("regresyon: eski/uygunsuz karşılaştırma verisi yoksa YANLIŞ ALARM yok (gerçek veride yakalanan hata)", not any("skor artık" in x for x in d["warnings"]))
d = W.evaluate_drift({"trigger": {}}, MEASURED, None)
ok("veri yoksa uydurma yok: 'hesaplanamadı' uyarısı", any("hesaplanamadı" in x for x in d["warnings"]) and d["metrics"]["lift_4h"] is None)
d = W.evaluate_drift(summ(l4=1.8), MEASURED, {"metrics": {"lift_4h": 1.7}})
ok("önceki haftaya göre fark notu", any("+0.10" in x for x in d["notes"]), str(d["notes"]))
msg = W.format_report(summ(), W.evaluate_drift(summ(), MEASURED, None), 27.4)
ok("rapor: lift, IC, güvence ve dürüst uyarı satırı", "1.72" in msg and "Salı 13:30" in msg and "korunuyor" in msg and "kâr garantisi değildir" in msg and "27 dk" in msg)
bad = W.format_report(summ(l4=1.1, ci=(0.8, 1.4)), W.evaluate_drift(summ(l4=1.1, ci=(0.8, 1.4)), MEASURED, None), 5)
ok("rapor: uyarı varsa UYARI bölümü, 'korunuyor' YOK", "UYARI" in bad and "korunuyor" not in bad)
ok("HTML kaçışı", "&lt;" in W.format_report(dict(summ(), universe={"trigger": "<b>x</b>"}), W.evaluate_drift(summ(), MEASURED, None), 1))

# ── çalıştırma (sahte runner)
async def fake_ok(outdir):
    return dict(summ(), status="OK")
async def fake_err(outdir):
    return {"status": "ERROR", "error": "Binance erişilemedi"}
async def fake_boom(outdir):
    raise RuntimeError("beklenmedik")

sent = []
w3 = W.WeeklyResearch(tempfile.mkdtemp()); w3.runner = fake_ok; w3.send_fn = lambda t: sent.append(t) or True
now = T("2026-10-13 13:31")
res = asyncio.run(w3.run_once(now))
ok("başarılı çalışma: OK, Telegram'a TEK mesaj", res["status"] == "OK" and res["sent"] and len(sent) == 1 and "HAFTALIK MTF DOĞRULAMA" in sent[0])
ok("durum kalıcı: hafta kilidi + son sonuç", w3.state["last_week"] == W.week_key(now) and w3.state["last_status"] == "OK" and not w3.due(T("2026-10-13 15:00")))
w3b = W.WeeklyResearch(w3.data_dir)
ok("yeniden başlatma sonrası da aynı hafta tekrarlanmaz", not w3b.due(T("2026-10-13 15:00")) and w3b.state["last_status"] == "OK")
w3.state["last_week"] = ""
res2 = asyncio.run(w3.run_once(T("2026-10-20 13:31")))
ok("ikinci hafta: önceki haftayla karşılaştırma notu", "Geçen haftaya göre" in sent[1])
sent.clear()
w4 = W.WeeklyResearch(tempfile.mkdtemp()); w4.runner = fake_err; w4.send_fn = lambda t: sent.append(t) or True
r4 = asyncio.run(w4.run_once(now))
ok("hat hatası: HATA mesajı gider, sayı üretilmez, durum ERROR", r4["status"] == "ERROR" and "HATA" in sent[0] and "Binance erişilemedi" in sent[0] and w4.state["last_status"] == "ERROR")
ok("hata sonrası aynı hafta tekrar denenmez (döngü ve kaynak israfı yok)", not w4.due(T("2026-10-13 16:00")))
w5 = W.WeeklyResearch(tempfile.mkdtemp()); w5.runner = fake_boom; w5.send_fn = lambda t: True
r5 = asyncio.run(w5.run_once(now))
ok("beklenmeyen istisna yutulur (bot çökmez), durum ERROR, running sıfırlanır", r5["status"] == "ERROR" and not w5.running)
async def slow(outdir):
    await asyncio.sleep(0.3)
    return dict(summ(), status="OK")
w6 = W.WeeklyResearch(tempfile.mkdtemp()); w6.runner = slow; w6.send_fn = lambda t: True
async def two():
    a = asyncio.create_task(w6.run_once(now)); await asyncio.sleep(0.05); b = await w6.run_once(now); return b, await a
b, a = asyncio.run(two())
ok("eşzamanlı ikinci çağrı ALREADY_RUNNING", b["status"] == "ALREADY_RUNNING" and a["status"] == "OK")
st = w3.status(T("2026-10-13 14:00"))
ok("durum ucu: sonraki çalışma, program, son sonuç", st["next_run_tsi"] == "2026-10-20 13:30" and "Salı 13:30" in st["schedule"] and st["last_status"] == "OK")

# ── orkestratör özeti (gerçek betik fonksiyonu)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import mtf_weekly as MW
short = {"meta": {"obs": 1}, "S5_test_composites": {"score_current": {"ic_fwd4": {"ic": -0.01, "t": -0.9}, "top4_fwd4": {"excess_pct": -0.04, "net_mean_pct": -0.2}, "events": {"lift_top10pct": 0.76}}}}
wf_ = {"cur": {"ic": -0.01}, "prior": {"ic": 0.017}, "adapt": {"ic": 0.03}}
long_ = {"meta": {"obs": 2}, "ic": {"rsi_4h": {"fwd24": {"ic": -0.017}}, "foo": {"fwd24": {"ic": 1}}}, "monthly": {"rsi_4h": {"2026-10": -0.1}}, "buckets": {"xr_4h": [{"range": "[1.6,100)", "mean": 0.1, "up_pct": 44}]}}
trig = {"universe": {"obs": 3}, "with_absolute_floor": {"1h": {"lift": 1.9}, "4h": {"lift": 1.7}}, "first_half": {"4h": {"lift": 1.5}}, "second_half": {"4h": {"lift": 1.9}}}
sm = MW.summarize(short, long_, trig, wf_)
ok("orkestratör özeti: eski skor IC, tetik lift, XR aşırı uç, uzun IC (yalnız seçili)", sm["scores_short_panel_test"]["score_current"]["ic_4h"] == -0.01 and sm["trigger"]["with_floor_4h"]["lift"] == 1.7 and "foo" not in sm["long_ic_24h"] and sm["xr_extreme_bucket_24h"][0]["up_pct"] == 44)
ok("özet, sapma değerlendirmesiyle uyumlu şema (uçtan uca)", W.evaluate_drift(sm, MEASURED, None)["metrics"]["lift_4h"] == 1.7 and W.evaluate_drift(sm, MEASURED, None)["metrics"]["ic_layered"] == 0.017)
print(f"\nTAMAM: {n} kontrol geçti")
