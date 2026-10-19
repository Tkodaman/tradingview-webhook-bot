"""Otonom motor kapsamı testleri (düz assert): python tests/test_autonomous_scope.py
Kural (kullanıcı kararı 17 Eki 2026): yalnız KÂĞIT mod; global kripto + NASDAQ; BinanceTR/BIST hariç; adaylar router podyumu."""
import asyncio, os, sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
os.environ["USE_POSTGRES"] = "false"

from services.engine import autonomous_loop as AL


def row(sym, market, rank, elig=True):
    return {"symbol": sym, "market": market, "rank_index": rank, "podium_eligible": elig}


def irow(sym, market, key, **kw):
    d = {"symbol": sym, "market": market, "rank_key": key, "rank_index": 9, "podium_eligible": False, "decision_gate": "ALLOW_ENTRY", "tier": 1,
         "momentum_phase": "NEUTRAL", "is_flash": True, "pfield": {}}
    d.update(kw)
    return d


def test_initiative_candidates_need_signal_no_veto_healthy_phase():
    from services.engine import initiative_ledger as IL
    rows = [irow("OK1USDT", "CRYPTO", 50), irow("OK2USDT", "CRYPTO", 60), irow("OK3USDT", "CRYPTO", 40),
            irow("VETOUSDT", "CRYPTO", 99, pfield={"veto": True}), irow("PANICUSDT", "CRYPTO", 99, momentum_phase="PANIC_DUMP"),
            irow("NOSIGUSDT", "CRYPTO", 99, is_flash=False), irow("BLOCKUSDT", "CRYPTO", 99, decision_gate="DATA_BLOCKED"),
            irow("PODUSDT", "CRYPTO", 99, podium_eligible=True), irow("LINK_TRY", "CRYPTO", 99), irow("THYAO.IS", "BIST", 99),
            irow("NVDA", "NASDAQ", 55), irow("REVUSDT", "CRYPTO", 99, is_reversal=True)]
    got = [r["symbol"] for r in IL.candidates(rows, scope_fn=AL.is_engine_scope)]
    assert sorted(g for g in got if g.endswith("USDT")) == ["OK1USDT", "OK2USDT"], got       # market başına en çok 2, en yüksek rank_key
    assert "NVDA" in got
    for bad in ("VETOUSDT", "PANICUSDT", "NOSIGUSDT", "BLOCKUSDT", "PODUSDT", "LINK_TRY", "THYAO.IS", "REVUSDT"):
        assert bad not in got, bad


def test_initiative_ledger_writes_only_when_asked_and_not_in_test_mode(tmp_path=None):
    import tempfile, json as _j
    from services.engine import initiative_ledger as IL
    p = os.path.join(tempfile.mkdtemp(), "ini.jsonl")
    IL.note_entry(irow("OK1USDT", "CRYPTO", 50), 1.23, path=p)
    rec = _j.loads(open(p, encoding="utf-8").read().strip())
    assert rec["symbol"] == "OK1USDT" and rec["price"] == 1.23 and "FLASH" in rec["signals"], rec
    before = os.path.exists(IL.PATH) and os.path.getsize(IL.PATH)
    IL.note_entry(irow("TESTUSDT", "CRYPTO", 1), 1.0)            # test modunda (FEED_HEALTH_NO_THREAD=1) gerçek dosyaya yazılmaz
    assert (os.path.exists(IL.PATH) and os.path.getsize(IL.PATH)) == before


def test_scope_excludes_binance_tr_and_bist():
    assert AL.is_engine_scope("BTCUSDT", "CRYPTO") and AL.is_engine_scope("NVDA", "NASDAQ")
    assert not AL.is_engine_scope("LINK_TRY", "CRYPTO") and not AL.is_engine_scope("BTCTRY", "CRYPTO")
    assert not AL.is_engine_scope("THYAO.IS", "BIST") and not AL.is_engine_scope("THYAO", "BIST")


def test_candidates_are_top4_podium_per_market_only():
    rows = ([row(f"C{i}USDT", "CRYPTO", i) for i in range(1, 8)] + [row("OFFUSDT", "CRYPTO", 0, elig=False)]
            + [row(f"N{i}", "NASDAQ", i) for i in range(1, 7)] + [row("THYAO.IS", "BIST", 1), row("LINK_TRY", "CRYPTO", 1)])
    got = AL.podium_candidates(rows)
    assert got.count("C1USDT") == 1 and [s for s in got if s.endswith("USDT")] == ["C1USDT", "C2USDT", "C3USDT", "C4USDT"] or \
        sorted(s for s in got if s.endswith("USDT")) == ["C1USDT", "C2USDT", "C3USDT", "C4USDT"], got
    assert sorted(s for s in got if s.startswith("N")) == ["N1", "N2", "N3", "N4"]
    assert "OFFUSDT" not in got and "THYAO.IS" not in got and "LINK_TRY" not in got, "podyum dışı / BIST / TRY aday olamaz"


def test_pacing_reads_opened_at_not_missing_created_at():
    """Eski kod var olmayan created_at'i arıyordu -> aşamalı alım hiç çalışmıyordu."""
    now = datetime.now(timezone.utc)
    mk = lambda m, st, mins: NS(market=m, status=st, opened_at=(now - timedelta(minutes=mins)).isoformat())
    pos = {"a": mk("CRYPTO", "OPEN", 1.0), "b": mk("CRYPTO", "OPEN", 30), "c": mk("NASDAQ", "OPEN", 0.1), "d": mk("CRYPTO", "CLOSED_SL", 0.2)}
    m = AL.minutes_since_last_open(pos, "CRYPTO")
    assert m is not None and m < 2.0, m                       # en yeni açık kripto 1 dk: 2 dk kapısı BEKLETİR
    assert AL.minutes_since_last_open({}, "CRYPTO") is None
    assert AL.minutes_since_last_open({"x": mk("CRYPTO", "OPEN", 45)}, "CRYPTO") >= 2.0


def test_engine_does_nothing_outside_paper_mode():
    called = []
    real_fetch = AL.tradingview_live_client.fetch_live_market_data
    AL.tradingview_live_client.fetch_live_market_data = lambda: called.append(1) or {}
    real_mode = AL.settings.trading_mode
    try:
        AL.settings.trading_mode = "LIVE"
        asyncio.run(AL.AutonomousEngine()._run_cycle())
        assert not called, "LIVE modda veri çekmeden/emir üretmeden çıkmalı"
    finally:
        AL.settings.trading_mode = real_mode
        AL.tradingview_live_client.fetch_live_market_data = real_fetch


def test_futures_symbol_format_for_funding_radar():
    assert AL.futures_symbol("BTCUSDT") == "BTC/USDT:USDT" and AL.futures_symbol("1000PEPEUSDT") == "1000PEPE/USDT:USDT"


def test_hedge_trigger_is_not_fabricated():
    src = open(os.path.join(ROOT, "services/engine/autonomous_loop.py"), encoding="utf-8").read()
    assert "-3.5 if btc_rsi" not in src and "drop simülasyonu" not in src, "RSI'dan uydurulan BTC düşüşü kalmamalı"


def _cycle(live, matrix, mhv=None, mode="PAPER"):
    """Tek döngüyü sahte veriyle çalıştırır; process_order çağrılarını döndürür."""
    import routers.market_router as MRT
    import services.order_router as OR
    from services.risk_engine import market_hours as MH
    sent = []
    real = (AL.tradingview_live_client.fetch_live_market_data, MRT.get_live_buy_sell_wait_matrix, OR.process_order,
            MH.market_hours_validator, AL.settings.trading_mode)
    async def fake_matrix(): return matrix
    AL.tradingview_live_client.fetch_live_market_data = lambda: live
    MRT.get_live_buy_sell_wait_matrix = fake_matrix
    OR.process_order = lambda sig, *a, **k: sent.append((sig.symbol, sig.action)) or {"status": "success"}
    if mhv is not None:
        MH.market_hours_validator = mhv
    AL.settings.trading_mode = mode
    try:
        eng = AL.AutonomousEngine()
        async def fake_funding(sym): return {"fundingRate": 0.0001}
        eng.binance_futures.fetch_funding_rate = fake_funding
        asyncio.run(eng._run_cycle())
        asyncio.run(eng._run_cycle())          # ikinci tur: 5 dk bekleme (cooldown) tekrar emri engeller
    finally:
        (AL.tradingview_live_client.fetch_live_market_data, MRT.get_live_buy_sell_wait_matrix, OR.process_order,
         MH.market_hours_validator, AL.settings.trading_mode) = real
    return sent


def _tick(price=100.0):
    return {"price": price, "EMA200|60": price * 0.99, "RSI|60": 50, "adx": 20, "volume_ratio": 1.5}


def test_full_cycle_buys_only_podium_candidates_once():
    """Eski motor her sembolde UnboundLocalError (settings) yutup hiç emir üretemiyordu."""
    live = {"BTCUSDT": _tick(), "OFFUSDT": _tick(), "LINK_TRY": _tick()}
    matrix = [row("BTCUSDT", "CRYPTO", 1), row("OFFUSDT", "CRYPTO", 2, elig=False), row("LINK_TRY", "CRYPTO", 3)]
    sent = _cycle(live, matrix)
    assert sent == [("BTCUSDT", "BUY")], sent        # podyumdaki tek aday, bir kez; TRY ve podyum dışı yok


def test_nasdaq_candidate_skipped_outside_regular_session():
    ns = type("V", (), {"is_market_open": staticmethod(lambda s, **k: (True, "", {"session": "POST_MARKET"}))})()
    assert _cycle({"NVDA": _tick()}, [row("NVDA", "NASDAQ", 1)], mhv=ns) == []
    rs = type("V", (), {"is_market_open": staticmethod(lambda s, **k: (True, "", {"session": "REGULAR"}))})()
    assert _cycle({"NVDA": _tick()}, [row("NVDA", "NASDAQ", 1)], mhv=rs) == [("NVDA", "BUY")]


def test_live_mode_cycle_places_no_orders():
    assert _cycle({"BTCUSDT": _tick()}, [row("BTCUSDT", "CRYPTO", 1)], mode="LIVE") == []


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f(); print("OK", f.__name__)
    print(f"{len(fns)} test geçti")
