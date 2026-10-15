"""Dinamik bant: eşikler varlığın günlük oynaklığına / piyasa yönüne / BTC'ye göre (python tests/test_dynamic_bands.py)"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)

from services.engine import dynamic_bands as DB
from services.engine import fair_rank as FR

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


BASE = FR.cont_limits(0.5)          # %8 / RSI 66 / yol %3 (tipik varlık)
rows = [{"market": "CRYPTO", "vol_d": v} for v in (2, 3, 4, 4, 4, 5, 6, 8)] + [{"market": "NASDAQ", "vol_d": 2.0}]
refs = DB.group_refs(rows)

# ── grup referansı
ok("grup medyanı ölçülür (kripto 8 varlık -> %4)", refs.get("CRYPTO") == 4.0, str(refs))
ok("az veri (NASDAQ 1 varlık) -> referans yok", "NASDAQ" not in refs)

# ── tipik varlık: hiçbir eşik değişmez (yeniden dağıtım, gevşetme değil)
b_typ = DB.band(4.0, "CRYPTO", refs, {"state": "NEUTRAL"})
L_typ = DB.scaled_cont_limits(BASE, b_typ)
ok("tipik varlık ölçek 1.0", b_typ["scale"] == 1.0 and b_typ["k_vol"] == 1.0)
ok("tipik varlıkta değişim/RSI/yol/iğne aynen", L_typ["max_chg"] == BASE["max_chg"] and L_typ["max_rsi"] == BASE["max_rsi"]
   and L_typ["min_runway"] == BASE["min_runway"] and L_typ["max_wick"] == 1.2, str(L_typ))

# ── oynak / sakin varlık
b_hi = DB.band(9.0, "CRYPTO", refs, {"state": "NEUTRAL"})
L_hi = DB.scaled_cont_limits(BASE, b_hi)
ok("oynak varlık (%9/gün) sınırı genişler", L_hi["max_chg"] > BASE["max_chg"] * 2.0, str(L_hi))
ok("oynak varlık daha ÇOK yol ister (duvar kapısı sıkılaşır)", L_hi["min_runway"] > BASE["min_runway"])
ok("oynak varlıkta iğne toleransı da büyür", L_hi["max_wick"] > 1.2)
b_lo = DB.band(1.5, "CRYPTO", refs, {"state": "NEUTRAL"})
ok("sakin varlıkta sınır daralır, alt tavan 0.6", b_lo["k_vol"] == 0.6 and DB.scaled_cont_limits(BASE, b_lo)["max_chg"] < BASE["max_chg"])
ok("aşırı oynak varlık üst tavan 2.2", DB.band(50.0, "CRYPTO", refs)["k_vol"] == 2.2)

# ── veri yoksa ölçek yok (uydurma yok)
ok("vol_d yok -> 1.0 (VERI_YOK)", DB.band(None, "CRYPTO", refs)["scale"] == 1.0 and DB.band(None, "CRYPTO", refs)["src"] == "VERI_YOK")
ok("grup referansı yok -> 1.0 (GRUP_YOK)", DB.band(3.0, "NASDAQ", refs)["k_vol"] == 1.0 and DB.band(3.0, "NASDAQ", refs)["src"] == "GRUP_YOK")

# ── piyasa yönü
on, off = DB.band(4.0, "CRYPTO", refs, {"state": "RISK_ON"}), DB.band(4.0, "CRYPTO", refs, {"state": "RISK_OFF"})
ok("RISK_ON genişletir, RISK_OFF daraltır", on["scale"] > 1.0 > off["scale"])
ok("RSI tavanı yönle +/-3", DB.scaled_cont_limits(BASE, on)["max_rsi"] == BASE["max_rsi"] + 3 and DB.scaled_cont_limits(BASE, off)["max_rsi"] == BASE["max_rsi"] - 3)

# ── BTC oranı
bb = DB.band(4.0, "CRYPTO", refs, {"state": "NEUTRAL", "btc_4h": 4.0})
ok("BTC +%4 iken alt +%6 -> parite ~+%1.9", abs(DB.btc_relative_4h(6.0, "SOLUSDT", "CRYPTO", bb) - 1.923) < 0.01)
ok("BTC'nin kendisi mutlak", DB.btc_relative_4h(6.0, "BTCUSDT", "CRYPTO", bb) == 6.0)
bd = DB.band(4.0, "CRYPTO", refs, {"state": "NEUTRAL", "btc_4h": -3.0})
ok("BTC düşerken mutlak değişim (pariteyle gevşetme yok)", DB.btc_relative_4h(6.0, "SOLUSDT", "CRYPTO", bd) == 6.0)
ok("hisse BTC'den etkilenmez", DB.btc_relative_4h(6.0, "AAPL", "NASDAQ", bb) == 6.0)
ok("eksik 4s değişim -> None", DB.btc_relative_4h(None, "SOLUSDT", "CRYPTO", bb) is None)

# ── kapıya etkisi (ekrandaki STRK benzeri: gün +%24.5)
args = dict(chg_pct=24.5, rsi=60.0, peak_drawdown_pct=0.5, pos_in_candle=0.6, runway_pct=12.0, vol_ratio=1.6, cmf=0.08,
            xray_ratio=1.2, is_green_candle=True, is_trap=False, tape_block=False, accel_wide=False)
ok("tipik varlıkta +%24.5 'geç' kalır", not FR.is_continuation(**args, limits=L_typ))
b_strk = DB.band(14.0, "CRYPTO", refs, {"state": "RISK_ON"})
L_strk = DB.scaled_cont_limits(BASE, b_strk)
ok("çok oynak varlıkta +%18 bant içinde (tipikte geç)", FR.is_continuation(**{**args, "chg_pct": 18.0}, limits=L_strk)
   and not FR.is_continuation(**{**args, "chg_pct": 18.0}, limits=L_typ))
ok("ölçek tavanı (2.5): +%24.5 oynak varlıkta da geç (1.5 günlük normal hareketten fazla)", not FR.is_continuation(**args, limits=L_strk))
diag = FR.continuation_diagnosis(**{**args, "chg_pct": 40.0}, limits=DB.scaled_cont_limits(BASE, b_strk))
ok("gerekçe metni dinamik sınırı yazar", any(d["code"] == "CHG" and "%0-20" in d["text"] for d in diag), str(diag))

# ── ivme kapısı ölçeği
ok("ivme: tipik kriptoda 4s +%6 aşırı", FR.accel_reasons(None, 6.0, None, "CRYPTO", scale=1.0) != [])
ok("ivme: oynak kriptoda (x2) 4s +%6 normal", FR.accel_reasons(None, 6.0, None, "CRYPTO", scale=2.0) == [])

# ── TP/SL
v = DB.vol_tp_sl(10.0, "CRYPTO", "NEUTRAL")
ok("kripto %10/gün -> SL %5, TP %9 (R 1.8)", v["sl"] == 5.0 and v["tp"] == 9.0, str(v))
ok("sakin kripto SL tabanı %1.2", DB.vol_tp_sl(1.0, "CRYPTO")["sl"] == 1.2)
ok("hisse SL tavanı %4.5", DB.vol_tp_sl(20.0, "NASDAQ")["sl"] == 4.5)
ok("RISK_OFF R:R düşer ama piyasa asgarisinin altına inmez", DB.vol_tp_sl(10.0, "CRYPTO", "RISK_OFF")["rr"] == 1.5)
ok("vol_d yoksa None (eski ATR yolu)", DB.vol_tp_sl(None, "CRYPTO") is None)

from services.risk_engine.dynamic_sl_tp import calculate_atr_based_tp_sl as C
legacy = C(entry_price=100.0, atr_pct=0.6, is_crypto=True)
ok("vol_d verilmezse eski sonuç aynen", legacy == C(entry_price=100.0, atr_pct=0.6, is_crypto=True, vol_d=None))
tp_b, sl_b = C(entry_price=100.0, atr_pct=0.6, is_crypto=True, vol_d=10.0, tape="NEUTRAL")
ok("vol_d verilince SL varlığın oynaklığına göre (%2.4 tavanı yok)", sl_b >= 4.0 and tp_b >= sl_b * 1.5 - 0.01, f"{tp_b} {sl_b}")
_tp_x, sl_x = C(entry_price=100.0, atr_pct=0.6, is_crypto=True, vol_d=40.0, tape="NEUTRAL")
ok("öğrenilmiş çarpan SL bant tavanını (%7) delemez", sl_x <= DB.SL_BOUNDS["CRYPTO"][1], str(sl_x))

print(f"\nTAMAM: {n} kontrol geçti")
