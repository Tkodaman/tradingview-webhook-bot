"""Telegram gerçek veri bildirimleri: olaylar, tekrar engeli, podyum, profil uyarısı (python tests/test_telegram_digest.py)"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"

from services.engine import telegram_digest as TD

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


def pos(sym="OP_TRY", sl=6.58, price=6.9, paper=False, **kw):
    d = dict(symbol=sym, broker="PAPER" if paper else "BinanceTR", is_paper=paper, currency="USD" if paper else "TRY",
             entry_price=6.815, current_price=price, stop_loss_price=sl, target_profit_price=7.292, unrealized_pnl=50.0,
             unrealized_pnl_pct=1.2, trailing_stop_activated=False, break_even_activated=False, status="OPEN",
             highest_price_seen=7.0, opened_at="2026-10-16T09:06:19", backup_stop_price=6.56)
    d.update(kw)
    return d


live, paper, st = TD.diff_positions({}, [pos()], [], first_run=True)
ok("ilk tur (restart): mesaj yok, yalnız durum kurulur", live == [] and paper == [] and len(st) == 1)
live, paper, st2 = TD.diff_positions(st, [pos()], [])
ok("değişiklik yoksa mesaj yok (tekrar YOK)", live == [] and paper == [])
live, _, st3 = TD.diff_positions(st2, [pos(sl=6.849, trailing_stop_activated=True)], [])
ok("stop yükseldi + kâr kilidi bildirilir", any("STOP YÜKSELDİ" in m and "kâr kilitli" in m for m in live), live)
ok("iz süren stop devreye girdi bildirilir", any("İZ SÜREN STOP" in m for m in live), live)
ok("stop yükseltilince fiyat stopa %0.74 yakın: bir kez uyarılır", any("STOPA YAKIN" in m for m in live), live)
live, _, st4 = TD.diff_positions(st3, [pos(sl=6.849, trailing_stop_activated=True)], [])
ok("aynı stop ikinci kez bildirilmez", live == [])
live, _, st5 = TD.diff_positions(st4, [pos(sl=6.849, price=6.88, trailing_stop_activated=True)], [])
ok("stopa yakın uyarısı stop yükseldiği turda (%0.74) verilmişti: tekrar yok", not any("STOPA YAKIN" in m for m in live), live)
live, _, st6 = TD.diff_positions(st5, [pos(sl=6.849, price=6.879, trailing_stop_activated=True)], [])
ok("stopa yakın uyarısı tekrar etmez", not any("STOPA YAKIN" in m for m in live), live)
hist = [{"symbol": "OP_TRY", "reason": "CLOSED_TRAILING", "net_pnl": 39.5, "entry_price": 6.815, "exit_price": 6.85}]
live, _, st7 = TD.diff_positions(st6, [], hist)
ok("kapanış: neden (Türkçe) + net + ₺", any("KAPANDI" in m and "iz süren stop" in m and "+39.50 ₺" in m for m in live), live)
ok("kapanan pozisyon durumdan düşer", st7 == {})
live, _, st8 = TD.diff_positions(st7, [pos(sym="LINK_TRY", opened_at="x")], [])
ok("yeni gerçek pozisyon + borsa yedek stopu bildirilir", any("YENİ POZİSYON" in m and "LINK_TRY" in m and "yedek stopu" in m for m in live), live)
live, paper, _ = TD.diff_positions(st8, [pos(sym="LINK_TRY", opened_at="x"), pos(sym="BCHUSDT", paper=True, opened_at="y")], [])
ok("kâğıt olay ANLIK gönderilmez, özete gider", live == [] and any("BCHUSDT" in m for m in paper), (live, paper))
ok("HTML kaçışı: < > güvenli", TD.esc("<b>x") == "&lt;b&gt;x")

rows = [dict(symbol="RUNEUSDT", rank_index=1, price=0.648, change_pct=0.78, momentum_phase="RELATIVE_STRENGTH", decision_gate="ALLOW_ENTRY",
             podium_eligible=True, atr_pct=0.41, volume_ratio=0.52, rsi=50.4, entry_ready=True),
        dict(symbol="SOLUSDT", rank_index=2, price=180.0, change_pct=1.5, momentum_phase="LATE_MOMENTUM", decision_gate="ALLOW_ENTRY",
             podium_eligible=False, atr_pct=0.9, volume_ratio=1.4, rsi=66, is_late_fomo=True)]
lines, syms = TD.podium_lines(rows)
ok("podyum: yalnız podyum-uygun önce", syms == ["RUNEUSDT"])
ok("kanıta dayalı profil uyarısı (yavaş + sessiz)", "yavaş" in lines[0] and "sessiz hacim" in lines[0], lines[0])
lines2, syms2 = TD.podium_lines([dict(rows[1], podium_eligible=False)])
ok("uygun yoksa ilk sıralar + geç kalınmış uyarısı", syms2 == ["SOLUSDT"] and "geç kalınmış" in lines2[0], lines2)

truth = {"strategy_tournament": {"stance": "DIP", "families": {"DIP": {"n": 31, "ort_net_%": 3.6}}},
         "scenario": {"CRYPTO": {"scenario": "YATAY_TESTERE", "posture": "BEKLE"}},
         "rank_variant_tournament": {"ileri": {"TABAN": {"n": 4, "ort_net_%": 0.1}, "ULAŞILIR": {"n": 4, "ort_net_%": 1.2}}}}
P = [pos(sl=6.849), pos(sym="BCHUSDT", paper=True, opened_at="t"), pos(sym="BCHUSDT", paper=True, opened_at="t")]
text, d1 = TD.build_digest(P, {"CRYPTO": rows}, truth, {}, ["🟢 kâğıt X"], now=1000.0, tz_label="16:30 TSİ")
ok("özet: gerçek pozisyon + borsa stopu + kâr kilidi", text and "borsa stopu 6.56" in text and "kâr kilitli" in text, text)
ok("özet: kopya kâğıt kaydı işaretlenir", "kopya kayıt: BCHUSDT" in text)
ok("özet: duruş + sıralama turnuvası lideri", "DIP" in text and "ULAŞILIR" in text)
ok("özet: kâğıt olaylar toplu", "kâğıt X" in text)
t2, d2 = TD.build_digest(P, {"CRYPTO": rows}, truth, d1, [], now=1900.0)
ok("aynı içerik 15 dk sonra GÖNDERİLMEZ", t2 is None)
t3, d3 = TD.build_digest(P, {"CRYPTO": rows}, truth, d1, [], now=1000.0 + 3700)
ok("60 dk sessizlikten sonra gönderilir", t3 is not None)
rows_b = [dict(rows[0], symbol="ADAUSDT")]
t4, _ = TD.build_digest(P, {"CRYPTO": rows_b}, truth, d3, [], now=1000.0 + 3800)
ok("podyum değişince gönderilir + değişim satırı", t4 and "girdi ADAUSDT" in t4 and "çıktı RUNEUSDT" in t4, t4)
print(f"\n{n} kontrol geçti.")
