"""Hareket radarı testleri (düz assert): python tests/test_surge_radar.py"""
import os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
os.environ["USE_POSTGRES"] = "false"

from services.engine import surge_radar as SR


def row(sym, rank, vol=1.0, c1=0.2, c4=0.5, market="CRYPTO", **kw):
    d = {"symbol": sym, "market": market, "price": 10.0, "volume_ratio": vol, "rsi": 55.0, "mtf_raw": {"chg_1h": c1, "chg_4h": c4},
         "rank_index": rank, "reason": "⏸️ Düzeltme Bekleniyor: tepeden alım kilitli", "is_market_open": True, "podium_eligible": False}
    d.update(kw)
    return d


def test_metis_case_surge_detected_with_honest_label():
    ok, note = SR.is_surge(row("METISUSDT", 28, vol=3.98, c1=1.6, c4=4.6))
    assert ok and "HAREKETLİ" in note and "hacim 4.0x" in note and "4s %+4.6" in note, note


def test_no_surge_without_volume_or_without_measured_fields():
    assert not SR.is_surge(row("A", 5, vol=1.4, c1=3.0, c4=6.0))[0], "hacim yoksa hareket sayılmaz"
    assert not SR.is_surge(row("A", 5, vol=4.0, c1=0.1, c4=0.4))[0], "hacim var ama fiyat kıpırdamamış"
    r = row("A", 5, vol=4.0); r["mtf_raw"] = {}
    assert not SR.is_surge(r)[0], "getiri ölçülmemişse uydurulmaz"
    assert not SR.is_surge(row("A", 5, vol=4.0, c1=2.0, is_market_open=False))[0], "kapalı piyasa (donuk fiyat)"
    assert not SR.is_surge(row("A", 5, vol=4.0, c1=2.0, market="BIST"))[0], "kapsam: kripto + NASDAQ"
    assert not SR.is_surge(row("A", 5, vol=4.0, c1=2.0, is_reversal=True))[0]


def test_select_appends_surge_beyond_cap_and_keeps_gates():
    rows = [row(f"C{i}USDT", i) for i in range(1, 31)]
    rows[27] = row("METISUSDT", 28, vol=4.0, c1=1.6, c4=4.6)
    out = SR.select(rows, 22)
    syms = [r["symbol"] for r in out]
    assert len(out) == 23 and syms[-1] == "METISUSDT" and syms[:22] == [f"C{i}USDT" for i in range(1, 23)]
    m = out[-1]
    assert m["reason"].startswith("⚡ HAREKETLİ") and "tepeden alım kilitli" in m["reason"] and m["podium_eligible"] is False, "kapı hükmü korunur"
    assert SR.select(out, 22)[-1]["reason"].count("HAREKETLİ") == 1, "etiket tekrar eklenmez"


def test_extra_cap_orders_by_volume_and_in_top_rows_are_flagged_not_duplicated():
    rows = [row(f"C{i}USDT", i) for i in range(1, 31)]
    for k, i in enumerate(range(23, 31)):                    # 8 hareketli cap dışında
        rows[i - 1] = row(f"S{i}USDT", i, vol=3.0 + k * 0.1, c1=2.0, c4=3.0)
    rows[4] = row("TOPUSDT", 5, vol=5.0, c1=2.0, c4=3.0)       # ilk-22 içinde hareketli
    out = SR.select(rows, 22)
    assert len(out) == 22 + SR.MAX_EXTRA and [r["symbol"] for r in out].count("TOPUSDT") == 1
    assert out[4].get("surge") is True and [r["volume_ratio"] for r in out[22:]] == sorted([r["volume_ratio"] for r in out[22:]], reverse=True)


def test_notify_throttles_per_symbol_and_per_hour_and_is_honest():
    SR.reset()
    sent = []
    send = lambda msg, key, cd: sent.append((key, msg))
    rows = [row("METISUSDT", 28, vol=4.0, c1=1.6, c4=4.6)]
    assert SR.notify(rows, send=send, now=1000.0) == 1 and SR.notify(rows, send=send, now=2000.0) == 0, "aynı sembol 3 sa'de bir"
    assert sent[0][0] == "SURGE_METISUSDT" and "METISUSDT" in sent[0][1] and "giriş kapıları değişmedi" in sent[0][1] and "tepeden alım kilitli" in sent[0][1]
    assert SR.notify(rows, send=send, now=1000.0 + SR.ALERT_PER_SYMBOL_S + 1) == 1, "süre dolunca yeniden"
    SR.reset(); sent.clear()
    many = [row(f"S{i}USDT", 30 + i, vol=4.0, c1=2.0, c4=3.0) for i in range(10)]
    assert SR.notify(many, send=send, now=5000.0) == SR.ALERT_PER_HOUR, "saatte en çok 6"
    assert SR.notify([row("QUIET", 3)], send=send, now=9000.0) == 0, "hareketsiz varlık için mesaj yok"
    SR.reset()


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f(); print("OK", f.__name__)
    print(f"{len(fns)} test geçti")
