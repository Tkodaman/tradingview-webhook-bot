"""29 Eki: borsada satılamayıp PENDING_CLOSE bekleyen GERÇEK TR pozisyonları (coinler kullanıcının kendi limit satış emrinde kilitli)
A1 panelinden kayboluyordu. Panelde görünmeli, hayalet OPEN kopya üretilmemeli, kullanıcının borsadaki emri gösterilmeli."""
import time
from types import SimpleNamespace

import pytest

pr = pytest.importorskip("routers.position_router")


def pos(status, paper=False):
    return SimpleNamespace(status=status, is_paper=paper)


def test_shown_rules():
    assert pr._shown(pos("OPEN"))
    assert pr._shown(pos("OPEN", paper=True))
    assert pr._shown(pos("PENDING_CLOSE"))                 # gerçek, kapatılamayan -> görünür
    assert not pr._shown(pos("PENDING_CLOSE", paper=True))  # kâğıt kapanış kuyruğu panelde gösterilmez
    assert not pr._shown(pos("CLOSED_SL"))
    assert not pr._shown(pos("RETRY_PENDING_CLOSE"))


def test_tr_open_orders_parsing_and_cache(monkeypatch):
    calls = []

    class Cl:
        def get_open_orders(self, sym):
            calls.append(sym)
            return [{"side": 1, "type": 1, "price": "89.8", "origQty": "95.82", "executedQty": "0", "createTime": 1793228688565}]

    import services.broker.factory as f
    monkeypatch.setattr(f, "get_broker", lambda name, *a, **k: SimpleNamespace(client=Cl(), is_tr=True))
    pr._orders_cache.clear()
    o = pr._tr_open_orders("RENDER_TRY")
    assert o == [{"side": "SELL", "type": "LIMIT", "price": 89.8, "qty": 95.82, "filled": 0.0, "created": 1793228688}]
    pr._tr_open_orders("RENDER_TRY")
    assert calls == ["RENDER_TRY"]                         # 60 sn önbellek: ikinci çağrı borsaya gitmez


def test_tr_open_orders_failure_is_safe(monkeypatch):
    class Bad:
        def get_open_orders(self, sym):
            raise RuntimeError("ağ yok")

    import services.broker.factory as f
    monkeypatch.setattr(f, "get_broker", lambda name, *a, **k: SimpleNamespace(client=Bad(), is_tr=True))
    pr._orders_cache.clear()
    assert pr._tr_open_orders("ALGO_TRY") == []
    pr._orders_cache["ICP_TRY"] = (time.time() - 999, [{"price": 135.0}])
    assert pr._tr_open_orders("ICP_TRY") == [{"price": 135.0}]   # hata: son bilinen emir gösterilmeye devam
