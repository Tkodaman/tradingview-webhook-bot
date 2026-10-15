"""order_router testi: ağır bağımlılıklar sahte modüllerle değiştirilir (python tests/test_order_router.py)."""
import os, sys, types, time
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass"); os.environ.setdefault("passphrase", "test-pass")


def fake(name, **attrs):
    m = types.ModuleType(name); m.__dict__.update(attrs); sys.modules[name] = m; return m


class FakeLTM:
    def __init__(self):
        self.positions, self.trade_history, self.cooldown_list = {}, [], {}
        self.closed = []
        self.is_paused = False
    def close_position(self, pid, reason):
        p = self.positions.pop(pid, None)
        if p: self.closed.append((pid, reason)); return {"id": pid}
        return None
    def open_position(self, **kw):
        p = NS(id="P1", symbol=kw["symbol"], market=kw.get("market", "NASDAQ"), status="OPEN",
               quantity=kw.get("qty_override") or 1, entry_price=kw.get("current_price", 100.0),
               nominal_value=100.0, target_profit_price=110.0, stop_loss_price=95.0)
        self.positions[p.id] = p; self.opened = kw; return p
    def open_shadow_position(self, **kw): return None
    def __getattr__(self, n):
        if n.startswith("_"): raise AttributeError(n)
        return MagicMock()

import logging
fake("core.logger", logger=logging.getLogger("t"))
ltm = FakeLTM()
fake("services.market_feed.live_stream", live_trade_manager=ltm)
fake("services.analyzer.agent", analyzer_agent=MagicMock())
fake("services.broker.factory", get_broker=lambda *a, **k: MagicMock())
fake("services.agent_consensus.council", council_engine=MagicMock())
# Gerçek Darwin motoru yerel data/darwin_evolution_state.json'daki (eski PANIC_CRASH) rejimi okur -> testler ortama bağlanır. Rejimi sabitle.
fake("services.engine.darwin_evolution_engine", darwin_evolution_engine=MagicMock(_last_known_regime="SIDEWAYS_TESTERE"))

from schemas.webhook import WebhookSignal
import services.order_router as R
from datetime import datetime as _real_dt, timezone as _tz


class _ClockDT(_real_dt):
    """Router saatini sabitler: gece kilidi (TSİ 02-05) testleri gece çalıştırınca düşürüyordu ('9 koşuda 1' aralıklı hata)."""
    fixed = _real_dt(2026, 10, 15, 9, 0, tzinfo=_tz.utc)          # TSİ 12:00 — kilit dışı

    @classmethod
    def now(cls, tz=None):
        return cls.fixed if tz is not None else cls.fixed.replace(tzinfo=None)


R.datetime = _ClockDT


def sig(symbol, action, **kw):
    return WebhookSignal(symbol=symbol, action=action, passphrase="x", price=kw.pop("price", 100.0),
                         timestamp_ms=int(time.time() * 1000), **kw)


def test_exit_fast_path_never_blocked():
    ltm.positions.clear(); ltm.closed.clear()
    ltm.positions["P0"] = NS(id="P0", symbol="AAPL", market="NASDAQ", status="OPEN")
    # Konsey/analizör/piyasa saati patlasa bile çıkış çalışmalı
    R.council_engine.evaluate.side_effect = RuntimeError("boom")
    r = R.process_order(sig("AAPL", "CLOSE"))
    assert r["status"] == "success" and r["closed"] is True, r
    assert ltm.closed and ltm.closed[-1][0] == "P0"


def test_exit_without_position_is_ok():
    r = R.process_order(sig("MSFT", "SELL"))
    assert r["status"] == "success" and r["closed"] is False, r


def test_hold_ignored():
    r = R.process_order(sig("AAPL", "HOLD"))
    assert r["status"] == "ignored", r


def test_bist_is_simulation_only():
    r = R.process_order(sig("THYAO.IS", "BUY"))
    assert r.get("status") != "success" or "SIM" in str(r).upper() or r.get("mode") == "SIMULATION", r


def _wire_happy(trading_mode="PAPER"):
    from core.config import settings
    settings.trading_mode = trading_mode
    ltm.positions.clear(); ltm.trade_history.clear(); ltm.cooldown_list.clear()
    R._freqtrade_cooldowns.clear()
    ltm.market_prices = {}
    R.council_engine.convene = lambda s: {"approved": True, "mode": "DIRECTIONAL", "score": 80.0, "reason": ""}
    R.analyzer_agent.analyze_and_evaluate = lambda s: {
        "risk_assessment": {"passed_hard_rules": True, "adjusted_quantity": float(s.quantity or 1), "rejection_reasons": []},
        "skills_audit": {"overall_skill_score": 70}}
    R.market_hours_validator.is_market_open = lambda sym, *a, **k: (True, "ok", {"session": "REGULAR"})
    R.market_hours_validator.is_nasdaq_opening_gap_phase = lambda *a, **k: False
    R.market_hours_validator.is_nasdaq_closing_soon = lambda *a, **k: False
    return settings


def test_entry_crypto_happy_path():
    st = _wire_happy()
    r = R.process_order(sig("BTCUSDT", "BUY", quantity=1.0, indicators={"atr_pct": 2.0}))
    assert r["status"] == "success", r
    if r["status"] == "rejected":
        # Reddedilirse sebebi bir İŞ KURALI olmalı, çökme değil
        assert r.get("reason"), r
    else:
        assert ltm.opened["capital"] <= 250.0 + 1e-6           # majör kripto tavanı
        assert ltm.opened["sl_pct"] > 0 and ltm.opened["tp_pct"] > ltm.opened["sl_pct"] * 1.0


def test_paper_crypto_never_reaches_broker():
    """PAPER modda kripto girişi Binance'e GİDMEZ (TR'de paper bayrağı yok sayılır); pozisyon kâğıt defterinde açılır."""
    from core.config import settings
    st = _wire_happy()
    st.binance_is_tr, st.crypto_live_override = True, True          # gerçek kurulum: TR gerçek borsa
    spy = MagicMock()
    old_gb = R.get_broker
    R.get_broker = spy
    try:
        r = R.process_order(sig("BTCUSDT", "BUY", quantity=1.0, indicators={"atr_pct": 2.0}))
    finally:
        R.get_broker = old_gb
    if r.get("status") == "success":
        assert r.get("mode") == "PAPER", r
        # Okuma (bakiye/mikro-senkron) serbest; YAZMA (emir, kapatma, bracket) yasak
        writes = {"place_market_order", "create_order", "place_order", "close_position", "update_bracket_orders"}
        called = {c[0] for c in spy.return_value.method_calls}
        assert not (called & writes), spy.return_value.method_calls
        assert ltm.opened["symbol"] == "BTCUSDT"


def _tr_live_run(authorize_result, flag=True):
    """Binance TR gerçek giriş yolu: kapı sonucu + bayrak ile process_order; (sonuç, broker casusu) döner."""
    from services.engine import tr_live_gate as G
    st = _wire_happy()
    st.binance_is_tr, st.crypto_live_override = True, True
    spy = MagicMock()
    spy.return_value.place_bracket_order.return_value = {"status": "success", "order_id": "77", "executed_qty": None}
    old_gb, old_auth = R.get_broker, G.authorize
    R.get_broker, G.authorize = spy, (lambda *a, **k: authorize_result)
    try:
        ind = {"atr_pct": 2.0}
        if flag:
            ind["tr_live"] = True
        r = R.process_order(sig("UNIUSDT", "BUY", quantity=1.0, price=7.0, indicators=ind))
    finally:
        R.get_broker, G.authorize = old_gb, old_auth
    return r, spy


_AUTH_OK = {"ok": True, "reason": "OK", "usdtry": 50.0,
            "caps": {"count": 0, "max_positions": 3, "alloc_try": 3333.33, "remaining_try": 10000.0}}


def test_tr_live_flag_with_gate_ok_reaches_broker():
    """Kapı onaylarsa PAPER modda bile GERÇEK Binance TR emri gider; pozisyon gerçek defterde (live_tr=True) açılır ve tutar TL tavanına iner."""
    r, spy = _tr_live_run(_AUTH_OK)
    assert r.get("status") == "success" and r.get("mode") == "LIVE", r
    assert ltm.opened["live_tr"] is True, ltm.opened
    assert spy.return_value.place_bracket_order.call_count == 1
    assert ltm.opened["capital"] <= 3333.33 / 50.0 + 1e-6, ltm.opened["capital"]      # ~66.67$ (3.333 TL) tavanı


def test_tr_live_flag_with_gate_denied_falls_back_to_paper():
    """Router bayrağa güvenmez: kapı reddederse giriş KÂĞIT olur, borsaya yazma çağrısı yok."""
    r, spy = _tr_live_run({"ok": False, "reason": "KOTA_DOLU(3/3)", "usdtry": 50.0, "caps": {}})
    assert r.get("status") == "success" and r.get("mode") == "PAPER", r
    assert ltm.opened["live_tr"] is False
    writes = {"place_market_order", "create_order", "place_order", "close_position", "update_bracket_orders", "place_bracket_order"}
    assert not ({c[0] for c in spy.return_value.method_calls} & writes), spy.return_value.method_calls


def test_tr_live_without_flag_stays_paper_even_if_gate_would_allow():
    r, spy = _tr_live_run(_AUTH_OK, flag=False)
    assert r.get("mode") == "PAPER" and ltm.opened["live_tr"] is False, (r, ltm.opened)
    assert spy.return_value.place_bracket_order.call_count == 0


def test_tr_live_gate_exception_is_fail_closed():
    """Kapı patlarsa GÜVENLİ taraf: kâğıt giriş (gerçek emir yok)."""
    from services.engine import tr_live_gate as G
    _wire_happy().binance_is_tr = True
    spy = MagicMock()
    old_gb, old_auth = R.get_broker, G.authorize
    def boom(*a, **k): raise RuntimeError("kapı çöktü")
    R.get_broker, G.authorize = spy, boom
    try:
        r = R.process_order(sig("UNIUSDT", "BUY", quantity=1.0, price=7.0, indicators={"atr_pct": 2.0, "tr_live": True}))
    finally:
        R.get_broker, G.authorize = old_gb, old_auth
    assert r.get("mode") == "PAPER" and ltm.opened["live_tr"] is False, (r, ltm.opened)
    assert spy.return_value.place_bracket_order.call_count == 0


def _fill_crypto(n_paper, n_live):
    ltm.positions.clear()
    for i in range(n_paper):
        ltm.positions[f"PP{i}"] = NS(id=f"PP{i}", symbol=f"P{i}USDT", market="CRYPTO", status="OPEN", nominal_value=100.0, is_paper=True, tr_live=False)
    for i in range(n_live):
        ltm.positions[f"LL{i}"] = NS(id=f"LL{i}", symbol=f"L{i}USDT", market="CRYPTO", status="OPEN", nominal_value=60.0, is_paper=False, tr_live=True)


def test_total_quota_allows_paper_and_live_ledgers_side_by_side():
    """Kullanıcı kararı: 8 kâğıt + 5 gerçek TR. Eski toplam kota (10) 7 kâğıt + 5 gerçek = 12'yi PORTFOLIO_QUOTA_FULL ile reddederdi."""
    _wire_happy()
    _fill_crypto(7, 5)
    r = R.process_order(sig("BTCUSDT", "BUY", quantity=1.0, indicators={"atr_pct": 2.0}))
    assert r.get("status") == "success" and r.get("mode") == "PAPER", r


def test_paper_ledger_cap_is_8_and_live_positions_do_not_count():
    _wire_happy()
    _fill_crypto(8, 5)                                       # kâğıt defter dolu (8); 5 gerçek pozisyon bunu etkilemez
    r = R.process_order(sig("BTCUSDT", "BUY", quantity=1.0, indicators={"atr_pct": 2.0}))
    assert r.get("status") == "rejected" and "CORRELATION_LIMIT" in str(r), r
    _fill_crypto(7, 5)
    r = R.process_order(sig("ETHUSDT", "BUY", quantity=1.0, indicators={"atr_pct": 2.0}))
    assert r.get("status") == "success", r


def _tr_run_paper_full(authorize_result):
    """Kâğıt defter 8/8 doluyken TR bayraklı aday: TR'nin kendi kotası/bütçesi geçerli olmalı."""
    from services.engine import tr_live_gate as G
    st = _wire_happy()
    st.binance_is_tr, st.crypto_live_override = True, True
    _fill_crypto(8, 0)
    spy = MagicMock()
    spy.return_value.place_bracket_order.return_value = {"status": "success", "order_id": "78", "executed_qty": None}
    old_gb, old_auth = R.get_broker, G.authorize
    R.get_broker, G.authorize = spy, (lambda *a, **k: authorize_result)
    try:
        r = R.process_order(sig("UNIUSDT", "BUY", quantity=1.0, price=7.0, indicators={"atr_pct": 2.0, "tr_live": True}))
    finally:
        R.get_broker, G.authorize = old_gb, old_auth
        ltm.positions.clear()
    return r, spy


def test_tr_candidate_not_blocked_by_full_paper_ledger():
    """Kâğıt 8/8 dolu: TR adayı kâğıt kotasında elenmez; kapı onaylarsa GERÇEK TR emri gider (TR ayrı kota/bütçe)."""
    r, spy = _tr_run_paper_full(_AUTH_OK)
    assert r.get("status") == "success" and r.get("mode") == "LIVE", r
    assert spy.return_value.place_bracket_order.call_count == 1


def test_tr_denied_with_full_paper_ledger_does_not_overflow_paper():
    """Kâğıt dolu + TR kapısı reddetti: kâğıda DÜŞÜLMEZ (kâğıt kotası aşılmaz), borsaya yazma yok."""
    r, spy = _tr_run_paper_full({"ok": False, "reason": "SENARYO_BEKLE", "usdtry": 50.0, "caps": {}})
    assert r.get("status") == "rejected" and "PAPER_FULL_TR_REJECTED" in str(r), r
    writes = {"place_market_order", "create_order", "place_order", "close_position", "update_bracket_orders", "place_bracket_order"}
    assert not ({c[0] for c in spy.return_value.method_calls} & writes), spy.return_value.method_calls


def test_night_lock_blocks_altcoin_only_in_trt_02_05():
    """Gece kilidi saate bağlı davranışı açıkça test edilir (saat sabitlenir)."""
    _wire_happy()
    old = _ClockDT.fixed
    try:
        _ClockDT.fixed = _real_dt(2026, 10, 15, 0, 30, tzinfo=_tz.utc)        # TSİ 03:30
        r = R.process_order(sig("UNIUSDT", "BUY", quantity=1.0, price=7.0, indicators={"atr_pct": 2.0}))
        assert r.get("status") == "rejected" and "NOCTURNAL" in str(r.get("reason")), r
        _ClockDT.fixed = _real_dt(2026, 10, 15, 9, 0, tzinfo=_tz.utc)         # TSİ 12:00
        r = R.process_order(sig("UNIUSDT", "BUY", quantity=1.0, price=7.0, indicators={"atr_pct": 2.0}))
        assert "NOCTURNAL" not in str(r.get("reason")), r
    finally:
        _ClockDT.fixed = old
        ltm.positions.clear()


def test_entry_stock_happy_path_budget_cap():
    st = _wire_happy()
    r = R.process_order(sig("AAPL", "BUY", quantity=1.0, indicators={"atr_pct": 1.5}))
    assert isinstance(r, dict) and "status" in r, r
    if r["status"] == "success":
        assert ltm.opened["capital"] <= float(st.stock_budget_usd)


def test_negative_edge_rejected():
    _wire_happy()
    # TradingView hedefi: TP %0.3, SL %3 -> net R:R çok düşük -> reddedilmeli
    r = R.process_order(sig("AAPL", "BUY", quantity=1.0, take_profit=100.3, stop_loss=97.0))
    assert r["status"] == "rejected" and "NEGATIVE_EDGE" in str(r), r


def test_duplicate_position_rejected():
    _wire_happy()
    ltm.positions["X"] = NS(id="X", symbol="AAPL", market="NASDAQ", status="OPEN", nominal_value=100.0)
    r = R.process_order(sig("AAPL", "BUY", quantity=1.0))
    assert r["status"] == "rejected", r


def test_try_signal_converted_to_usdt():
    _wire_happy()
    R._usdt_try_rate = lambda: 40.0
    r = R.process_order(sig("BTCTRY", "BUY", quantity=1.0, price=4_000_000.0, indicators={"atr_pct": 2.0}))
    assert r["status"] == "success", r
    assert ltm.opened["symbol"] == "BTCUSDT", ltm.opened
    assert abs(ltm.opened["entry_price_override"] - 100_000.0) < 1e-6          # 4.000.000 TRY / 40
    assert ltm.opened["capital"] <= 250.0 + 1e-6                                # USD tavanı, TRY şişmesi yok


def test_try_signal_rejected_without_rate():
    _wire_happy()
    R._usdt_try_rate = lambda: 0.0
    r = R.process_order(sig("ETHTRY", "BUY", quantity=1.0, price=150_000.0))
    assert r["status"] == "rejected" and "TRY_QUOTE_RATE_UNAVAILABLE" in str(r), r


def test_alias_duplicate_and_cooldown():
    _wire_happy()
    ltm.positions["X"] = NS(id="X", symbol="BTCUSDT", market="CRYPTO", status="OPEN", nominal_value=100.0)
    R._usdt_try_rate = lambda: 40.0
    r = R.process_order(sig("BTCTRY", "BUY", quantity=1.0, price=4_000_000.0))
    assert r["status"] == "rejected", r                                          # aynı varlık, farklı kuote
    ltm.closed.clear()
    r0 = R.process_order(sig("BTCUSDT", "SELL"))
    assert r0["closed"] is True, r0                                      # cooldown başlar
    r = R.process_order(sig("BTCTRY", "BUY", quantity=1.0, price=4_000_000.0))
    assert r["status"] == "rejected" and "COOLDOWN" in str(r), r                 # alias ile atlatılamaz


def test_nan_indicator_ignored():
    _wire_happy()
    s = sig("AAPL", "BUY", quantity=1.0)
    s.indicators = {"volume_ratio": float("nan"), "atr_pct": float("nan")}
    assert R._ind(s, "volume_ratio", default=7.0) == 7.0
    assert R._ind(s, "atr_pct", "volatility", default=2.5) == 2.5


def test_sell_waits_for_pending_entry():
    import threading
    _wire_happy()
    ltm.positions.clear(); ltm.closed.clear()
    pos = NS(id="PP", symbol="ETHUSDT", market="CRYPTO", status="PENDING_BROKER", nominal_value=100.0)
    ltm.positions["PP"] = pos
    done = {}
    def entry():
        with R._ENTRY_LOCK:
            time.sleep(0.4); pos.status = "OPEN"
    th = threading.Thread(target=entry); th.start(); time.sleep(0.05)
    r = R.process_order(sig("ETHUSDT", "SELL"))
    th.join()
    assert r["closed"] is True and ltm.closed and ltm.closed[-1][0] == "PP", (r, ltm.closed)


def test_finalize_levels_floor_and_near_directive():
    from services.risk_engine.levels import finalize_levels
    tp, sl, info = finalize_levels("NEARUSDT", "CRYPTO", 5.0, 0.05, 3.0, 1.5)
    assert sl >= 5.0                      # NEAR yapısal nefes payı daraltılmaz
    assert info["net_rr"] >= 1.2 - 1e-6   # net R:R tabanı sağlanır
    assert info["be_pct"] >= 2.0          # kripto başa-baş eşiği >= %2 (kullanıcı direktifi)
    tp2, sl2, i2 = finalize_levels("AAPL", "NASDAQ", 200.0, 3.0, 4.0, 1.0)
    assert sl2 <= 3.5 + 1e-9 or sl2 >= 1.8 and i2["net_rr"] >= 1.2 - 1e-6


def test_be_trigger_never_below_two_percent():
    from services.risk_engine.asset_intelligence import asset_intelligence_engine as A
    for price in (1.25, 2.51, 9.99, 1e-5, 2.3e-5, 0.0003, 1e-8):
        p = A.get_asset_profile("NEARUSDT", "CRYPTO", entry_price=price)
        assert p.be_trigger_price >= price * 1.02 * (1 - 1e-9), (price, p.be_trigger_price)
        assert p.safe_be_buffer_pct >= 0.40         # BE kilidi gidiş-dönüş maliyetini karşılar


def test_floor_step_decimal():
    from services.broker.binance_bridge import _floor_step
    assert _floor_step(0.0025, 0.00001, 5) == 0.0025
    assert _floor_step(0.3, 0.1, 1) == 0.3
    assert _floor_step(0.00259, 0.00001, 5) == 0.00259


def test_sizing_risk_matches_final_stop():
    from services.risk_engine.levels import finalize_levels
    st = _wire_happy()
    r = R.process_order(sig("AAPL", "BUY", quantity=1.0, price=200.0, indicators={"atr_pct": 1.7}))
    assert r["status"] == "success", r
    o = ltm.opened
    _, fsl, _ = finalize_levels("AAPL", "NASDAQ", 200.0, o["atr_value"], o["tp_pct"], o["sl_pct"])
    risk_usd = o["capital"] * fsl / 100.0
    assert risk_usd <= float(st.stock_budget_usd) * 0.01 * 1.02, (risk_usd, fsl)   # gerçek risk <= bütçenin ~%1'i


def test_exit_queued_when_entry_in_progress():
    _wire_happy()
    ltm.positions.clear()
    p = NS(id="Q1", symbol="AAPL", market="NASDAQ", status="PENDING_BROKER", nominal_value=100.0)
    ltm.positions["Q1"] = p
    r = R.process_order(sig("AAPL", "SELL"))
    assert r.get("queued") is True and getattr(p, "exit_requested", False), r


if __name__ == "__main__":
    failed = 0
    for n, f in sorted(globals().items()):
        if n.startswith("test_"):
            try: f(); print("PASS", n)
            except Exception as e:
                failed += 1; import traceback; print("FAIL", n); traceback.print_exc()
    sys.exit(1 if failed else 0)
