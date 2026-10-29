"""KULLANICI EMRİ KORUMASI (29 Eki, kullanıcı kararı): borsada kullanıcının kendi satış emri olan gerçek TR varlığını bot SATMAZ.
Ağ ve veritabanı YOK: borsa sahte nesneyle, LiveTradeManager yöntemleri hafif bir taslak (stub) nesne üzerinde çağrılır."""
from types import SimpleNamespace

import pytest

from services.broker import user_order_hold as uoh
from services.broker import tr_backup_stop

ls = pytest.importorskip("services.market_feed.live_stream")
LTM = ls.LiveTradeManager

USER_ORDER = {"orderId": "1373335696", "side": 1, "type": 1, "price": "89.8", "origQty": "95.82", "executedQty": "0"}
BOT_STOP = {"orderId": "555", "side": 1, "type": 4, "price": "80", "origQty": "95.82", "executedQty": "0"}


def tr_pos(**kw):
    d = dict(id="binance_tr_1793228412_RENDER_TRY", symbol="RENDER_TRY", market="CRYPTO", side="BUY", is_paper=False,
             is_binance_tr=True, status="PENDING_CLOSE", pending_close_reason="CLOSED_SL", close_error="kilitli",
             quantity=95.82242, current_price=81.35, entry_price=84.55, backup_stop_order_id=None)
    d.update(kw)
    return SimpleNamespace(**d)


class FakeClient:
    def __init__(self, orders=None, balances=None, fail_orders=False, fail_account=False):
        self.orders, self.balances = orders or [], balances
        self.fail_orders, self.fail_account = fail_orders, fail_account
        self.order_calls = 0
        self.sold = []

    def get_open_orders(self, sym):
        self.order_calls += 1
        if self.fail_orders:
            raise RuntimeError("ağ yok")
        return list(self.orders)

    def get_account(self):
        if self.fail_account:
            raise RuntimeError("ağ yok")
        return {"balances": self.balances}


def stub(positions=()):
    st = SimpleNamespace(positions={p.id: p for p in positions}, market_prices={}, saved=0, closed=[])
    st.save_state = lambda: setattr(st, "saved", st.saved + 1)
    st.close_position = lambda pid, reason, exit_price=None: st.closed.append((pid, reason, exit_price))
    return st


@pytest.fixture
def broker(monkeypatch):
    holder = {}
    import services.broker.factory as f
    monkeypatch.setattr(f, "get_broker", lambda name, *a, **k: SimpleNamespace(client=holder["client"], is_tr=True))
    return holder


# ----------------------------------------------------------------------------- saf kurallar
def test_applies_rules():
    assert uoh.applies(tr_pos(), "CLOSED_SL")
    assert uoh.applies(tr_pos(), "PARTIAL_TP")
    assert not uoh.applies(tr_pos(), "MANUAL_CLOSE")                      # panelden "Kapat": kullanıcının açık talebi
    assert not uoh.applies(tr_pos(), "CLOSED_BY_BROKER_TP_SL_OR_MANUAL")  # zaten borsada gerçekleşmiş kapanış kaydı
    assert not uoh.applies(tr_pos(), "CLOSED_SL_BORSA")
    assert not uoh.applies(tr_pos(is_paper=True), "CLOSED_SL")            # kâğıt
    assert not uoh.applies(tr_pos(market="NASDAQ", is_binance_tr=False, id="alpaca_X"), "CLOSED_SL")


def test_user_sell_orders_excludes_bot_stop_and_buys():
    buy = dict(USER_ORDER, side=0, orderId="9")
    got = uoh.user_sell_orders([USER_ORDER, BOT_STOP, buy], backup_order_id="555")
    assert got == [{"order_id": "1373335696", "price": 89.8, "qty": 95.82, "filled": 0.0}]


def test_vanished_and_exit_price():
    assert uoh.vanished(95.82, 0.0) and uoh.vanished(95.82, 0.5)          # toz
    assert not uoh.vanished(95.82, 95.82)
    assert uoh.exit_price_for_vanished(SimpleNamespace(user_orders=[{"price": 89.8}]), 81.0) == 89.8
    assert uoh.exit_price_for_vanished(SimpleNamespace(user_orders=[]), 81.0) == 81.0


def test_backup_stop_not_placed_on_user_managed():
    p = tr_pos(status="OPEN")
    assert tr_backup_stop.eligible(p)
    p.user_managed = True
    assert not tr_backup_stop.eligible(p)


# ----------------------------------------------------------------------------- canlı kapı (LiveTradeManager yöntemleri)
def test_hold_with_user_order_converts_pending_close_to_watch(broker):
    broker["client"] = FakeClient(orders=[USER_ORDER])
    p = tr_pos()
    st = stub([p])
    assert LTM._user_order_hold(st, p, "CLOSED_SL") is True
    assert p.user_managed and p.status == "OPEN" and p.held_close_reason == "CLOSED_SL"
    assert p.pending_close_reason == "" and p.close_error == "" and st.saved == 1
    assert p.user_orders[0]["price"] == 89.8
    # kalıcı: kullanıcı emri iptal etse de (borsada emir yok) bot satmaz; borsaya tekrar sorulmaz
    broker["client"].orders = []
    calls = broker["client"].order_calls
    assert LTM._user_order_hold(st, p, "CLOSED_TRAILING") is True
    assert broker["client"].order_calls == calls


def test_no_user_order_means_normal_flow(broker):
    broker["client"] = FakeClient(orders=[BOT_STOP])
    p = tr_pos(backup_stop_order_id="555")
    assert LTM._user_order_hold(stub([p]), p, "CLOSED_SL") is False      # yalnız botun kendi stopu var
    assert not getattr(p, "user_managed", False)


def test_order_read_failure_falls_back_to_normal_flow(broker):
    broker["client"] = FakeClient(fail_orders=True)
    p = tr_pos()
    assert LTM._user_order_hold(stub([p]), p, "CLOSED_SL") is False


def test_manual_close_is_never_held(broker):
    broker["client"] = FakeClient(orders=[USER_ORDER])
    p = tr_pos(user_managed=True)
    assert LTM._user_order_hold(stub([p]), p, "MANUAL_CLOSE") is False


def test_close_position_does_not_sell_held_asset(broker):
    broker["client"] = FakeClient(orders=[USER_ORDER])
    p = tr_pos(status="OPEN")
    st = stub([p])
    st._user_order_hold = lambda pos, r: LTM._user_order_hold(st, pos, r)
    assert LTM.close_position(st, p.id, "CLOSED_SL") is None
    assert p.status == "OPEN" and p.user_managed and not getattr(p, "_is_close_locked", False)


# ----------------------------------------------------------------------------- borsadan kaybolma (kullanıcının emri doldu)
def test_vanish_needs_two_verified_reads_then_closes_without_order(broker):
    p = tr_pos(status="OPEN", user_managed=True, user_orders=[{"price": 89.8}])
    st = stub([p])
    broker["client"] = FakeClient(balances=[{"asset": "ALGO", "free": "1", "locked": "0"}])   # RENDER yok
    LTM._sync_user_managed(st)
    assert st.closed == [] and p.user_vanish_strikes == 1
    LTM._sync_user_managed(st)
    assert st.closed == [(p.id, "CLOSED_BY_BROKER_TP_SL_OR_MANUAL", 89.8)]     # borsaya emir gitmeyen kayıt kapanışı, emir fiyatından


def test_vanish_ignores_empty_or_failed_account(broker):
    p = tr_pos(status="OPEN", user_managed=True)
    st = stub([p])
    broker["client"] = FakeClient(balances=[])
    LTM._sync_user_managed(st)
    LTM._sync_user_managed(st)
    assert st.closed == [] and not getattr(p, "user_vanish_strikes", 0)
    broker["client"] = FakeClient(fail_account=True)
    with pytest.raises(RuntimeError):
        LTM._sync_user_managed(st)                                                 # çağıran yakalar; hiçbir şey kapanmaz
    assert st.closed == []


def test_balance_back_resets_strikes_and_refreshes_orders(broker):
    p = tr_pos(status="OPEN", user_managed=True, user_vanish_strikes=1, user_orders=[{"price": 88.0}])
    st = stub([p])
    broker["client"] = FakeClient(orders=[USER_ORDER], balances=[{"asset": "RENDER", "free": "0.00242", "locked": "95.82"}])
    LTM._sync_user_managed(st)
    assert p.user_vanish_strikes == 0 and p.user_orders[0]["price"] == 89.8 and st.closed == []


def test_exit_loop_skips_user_managed():
    src = open(ls.__file__, encoding="utf-8").read()
    assert 'if getattr(pos, "user_managed", False):\n                continue' in src.replace("\r\n", "\n")
