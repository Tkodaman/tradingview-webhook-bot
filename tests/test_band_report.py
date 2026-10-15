"""Tahta kaydı + çıktı raporu: dinamik bant alanları ve 'bant etkisi' kıyası (python tests/test_band_report.py)"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)

from services.engine.board_recorder import row_of
import tools.board_outcome_report as BR

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


it = {"symbol": "inj usdt".replace(" ", ""), "price": 8.0, "vol_d": 10.7, "accel": [], "accel_static": ["chg_4h+9.8%"],
      "band": {"scale": 1.38, "k_vol": 1.2, "src": "VOL_D", "tape": "RISK_ON"}}
r = row_of(it, 1000.0)
ok("kayıt: bant alanları yazılır", r["vol_d"] == 10.7 and r["band_scale"] == 1.38 and r["band_k"] == 1.2 and r["band_src"] == "VOL_D"
   and r["band_tape"] == "RISK_ON" and r["accel_static"] == ["chg_4h+9.8%"], str(r))
ok("kayıt: bant yoksa alanlar boş (uydurma yok)", row_of({"symbol": "X"}, 1.0)["band_scale"] is None and row_of({"symbol": "X"}, 1.0)["accel_static"] == [])

ok("etki: statik geç / bant temiz -> GENİŞLETTİ", BR.band_effect(r) == "GENİŞLETTİ")
ok("etki: bant geç / statik temiz -> SIKILAŞTIRDI", BR.band_effect({**r, "accel": ["chg_1h+3%"], "accel_static": []}) == "SIKILAŞTIRDI")
ok("etki: ikisi de geç", BR.band_effect({**r, "accel": ["a"], "accel_static": ["b"]}) == "aynı (geç)")
ok("etki: ikisi de temiz", BR.band_effect({**r, "accel": [], "accel_static": []}) == "aynı (temiz)")
ok("etki: eski kayıt (bant öncesi) ayrı dilim", BR.band_effect({"symbol": "X", "accel": []}) == "kayıt yok")

ok("ölçek dilimi: oynak", BR.DIMS["bant ölçeği"](r) == "1.15-1.6 oynak")
ok("ölçek dilimi: veri yok", BR.DIMS["bant ölçeği"]({**r, "band_src": "VERI_YOK"}) == "veri yok")

tg, sl = BR.exits_for(r, 4.0, 2.0, 0.2, band_exits=True)
ok("--band-exits: kendi oynaklığından SL (%10.7/2)", abs(sl - 5.35) < 1e-6 and tg > sl, f"{tg} {sl}")
ok("--band-exits yoksa sabit hedef/stop", BR.exits_for(r, 4.0, 2.0, 0.2, band_exits=False) == (4.0, 2.0))
ok("oynaklık yoksa sabit hedef/stop", BR.exits_for({**r, "vol_d": None}, 4.0, 2.0, 0.2, band_exits=True) == (4.0, 2.0))

print(f"\nTAMAM: {n} kontrol geçti")
