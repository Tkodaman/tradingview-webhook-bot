"""Veri akışı sağlığı testleri (düz assert): python tests/test_feed_health.py"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
os.environ["USE_POSTGRES"] = "false"
os.environ["FEED_HEALTH_NO_THREAD"] = "1"            # testte arka plan iş parçacığı başlamasın

from services.engine import feed_health as FH

ALL_ACTIVE = {n: True for n in FH.SOURCES}


def test_states_ok_stale_warmup_nodata_inactive():
    t0, now = 1000.0, 1000.0 + 600
    last = {"TV_CRYPTO": now - 10, "TV_US": now - 200, "TV_BIST": now - 89}
    st = FH.evaluate(last, {"TV_US": 4}, now, t0, {**ALL_ACTIVE, "NASDAQ_FRESH": False})
    assert st["TV_CRYPTO"]["state"] == "OK"
    assert st["TV_US"]["state"] == "BAYAT" and st["TV_US"]["fail_streak"] == 4 and st["TV_US"]["age_s"] == 200.0, "200 sn > 3 x 30"
    assert st["TV_BIST"]["state"] == "OK", "89 sn <= 90 sn eşiği"
    assert st["NASDAQ_FRESH"]["state"] == "BEKLEMEDE", "kapalı seans: beklenmez"
    assert st["BINANCE_XRAY"]["state"] == "VERI_YOK", "ısınma bitti, hiç veri yok"
    warm = FH.evaluate({}, {}, 1100.0, 1000.0, ALL_ACTIVE)
    assert all(s["state"] == "ISINMA" for s in warm.values()), "süreç yeni başladı: alarm yok"


def test_plan_alerts_episode_logic():
    cur = lambda st: {"TV_US": {"state": st}}
    p = FH.plan_alerts(cur("BAYAT"), set(), {}, 1000.0)
    assert p["alarms"] == ["TV_US"] and p["episode"] == {"TV_US"}
    p2 = FH.plan_alerts(cur("BAYAT"), p["episode"], {"TV_US": 1000.0}, 1100.0)
    assert p2["alarms"] == [] and p2["recovers"] == [], "süren bayatlık yeniden uyarmaz"
    p3 = FH.plan_alerts(cur("OK"), p["episode"], {"TV_US": 1000.0}, 1200.0)
    assert p3["recovers"] == ["TV_US"] and p3["episode"] == set()
    assert FH.plan_alerts(cur("OK"), set(), {}, 1.0)["recovers"] == [], "alarmsız olay için toparlanma bildirimi yok"
    # bekleme süresinde bastırılan alarm: kaynak hâlâ bayatsa süre dolunca GÖNDERİLİR (sessiz kalmaz)
    sup = FH.plan_alerts(cur("BAYAT"), set(), {"TV_US": 1000.0}, 1500.0)
    assert sup["alarms"] == [] and sup["episode"] == set()
    due = FH.plan_alerts(cur("BAYAT"), set(), {"TV_US": 1000.0}, 1000.0 + FH.ALERT_COOLDOWN_S + 1)
    assert due["alarms"] == ["TV_US"]
    # seans kapanması/ısınma olayı kapatır, bildirim yok
    assert FH.plan_alerts(cur("BEKLEMEDE"), {"TV_US"}, {}, 5.0) == {"alarms": [], "recovers": [], "episode": set()}
    assert FH.plan_alerts(cur("VERI_YOK"), set(), {}, 5.0)["alarms"] == ["TV_US"]


def test_tick_sends_alarm_with_cooldown_and_recovery_notice():
    fh = FH.FeedHealth(started=0.0)
    sent = []
    act = {**ALL_ACTIVE, "NASDAQ_FRESH": False, "BINANCE_XRAY": False}

    def alive_crypto(t):                                  # kripto hep canlı: yalnız US ve BIST susar
        fh.beat("TV_CRYPTO", True, now=t - 5)

    for n in ("TV_CRYPTO", "TV_US", "TV_BIST"):
        fh.beat(n, True, now=1000.0)
    assert fh.tick(now=1010.0, send=sent.append, active=act) == [] and sent == []
    fh.beat("TV_US", False, now=1200.0)
    fh.beat("TV_US", False, now=1210.0)
    alive_crypto(1300.0)
    msgs = fh.tick(now=1300.0, send=sent.append, active=act)
    assert len(msgs) == 2 and sent == msgs, msgs
    assert any("TradingView NASDAQ" in m and "ardışık hata 2" in m for m in msgs) and any("BIST" in m for m in msgs)
    assert "kapıları değişmedi" in msgs[0], "uyarı dürüst: karar kapıları değişmez"
    alive_crypto(1400.0)
    assert fh.tick(now=1400.0, send=sent.append, active=act) == [], "süren bayatlık tekrar uyarmaz"
    fh.beat("TV_US", True, now=1500.0)
    alive_crypto(1510.0)
    rec = fh.tick(now=1510.0, send=sent.append, active=act)
    assert len(rec) == 1 and "toparlandı" in rec[0] and "NASDAQ" in rec[0]
    # yeniden bozulur ama 30 dk dolmadıysa yeni alarm gitmez (spam yok)...
    alive_crypto(1900.0)
    assert fh.tick(now=1900.0, send=sent.append, active=act) == [], "NASDAQ yine bayat ama bekleme süresi dolmadı"
    # ...ve kaynak hâlâ bayatsa bekleme süresi dolunca sessiz kalmadan uyarılır
    later = 1300.0 + FH.ALERT_COOLDOWN_S + 10.0
    alive_crypto(later)
    out = fh.tick(now=later, send=sent.append, active=act)
    assert any("TradingView NASDAQ" in m for m in out), "bastırılan alarm süre dolunca gönderilir"
    alive_crypto(later + 60.0)
    assert fh.tick(now=later + 60.0, send=sent.append, active=act) == [], "aynı olay için ikinci alarm yok"


def test_status_shape_and_failed_send_does_not_break():
    fh = FH.FeedHealth(started=0.0)
    act = {**ALL_ACTIVE, "NASDAQ_FRESH": False, "BINANCE_XRAY": False}
    st = fh.status(now=5000.0, active=act)
    assert st["ok"] is False and set(st["bad"]) == {"TV_CRYPTO", "TV_US", "TV_BIST"} and "rule" in st
    def boom(_m):
        raise RuntimeError("telegram yok")
    assert len(fh.tick(now=5000.0, send=boom, active=act)) == 3, "gönderim hatası izleyiciyi düşürmez"


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
            print("OK", n)
