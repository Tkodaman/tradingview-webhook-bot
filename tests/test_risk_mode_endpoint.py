"""risk-mode uç noktası await regresyon testi (düz assert): python tests/test_risk_mode_endpoint.py"""
import asyncio, os, sys
from types import SimpleNamespace as NS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
os.environ["USE_POSTGRES"] = "false"

import core.config as cfg
from routers import engine_router as ER
from services.market_feed import live_stream as LS


class FakeRunner:
    is_running = False
    called = 0

    async def evaluate_live_market_and_trigger(self):
        FakeRunner.called += 1
        return [{"symbol": "X", "action": "SKIP"}]


def test_set_risk_mode_awaits_the_scan_and_returns_plain_data():
    fake_settings = NS(current_risk_mode="NORMAL", max_risk_score_allowed=1, high_risk_threshold=2,
                       volume_anomaly_ratio_threshold=3, max_capital_per_trade_pct=4,
                       apply_risk_mode=lambda m: setattr(fake_settings, "current_risk_mode", m))
    fake_mgr = NS(auto_trade_enabled=False, save_auto_trade_flag=lambda: None)
    old = (cfg.settings, LS.live_trade_manager, ER.tv_auto_runner)
    cfg.settings, LS.live_trade_manager, ER.tv_auto_runner = fake_settings, fake_mgr, FakeRunner()
    try:
        out = asyncio.run(ER.set_risk_mode(ER.RiskModeRequest(mode="TIGHT")))
    finally:
        cfg.settings, LS.live_trade_manager, ER.tv_auto_runner = old
    assert asyncio.iscoroutinefunction(ER.set_risk_mode)
    assert out["status"] == "success" and out["current_mode"] == "TIGHT" and out["immediate_triggers"] == [{"symbol": "X", "action": "SKIP"}], out
    assert not asyncio.iscoroutine(out["immediate_triggers"]), "coroutine sızmamalı (500'e yol açıyordu)"
    assert FakeRunner.called == 1 and fake_mgr.auto_trade_enabled is True


if __name__ == "__main__":
    test_set_risk_mode_awaits_the_scan_and_returns_plain_data(); print("ok")
