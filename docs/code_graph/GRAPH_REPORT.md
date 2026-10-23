# Kod grafiği raporu

Modül: 328 | Kenar: 2523

Kenar türleri: EXTRACTED=2450, INFERRED=46, AMBIGUOUS=27

## God modüller (en çok bağlantılı, ilk 20)

- `services.market_feed.live_stream` (services/market_feed/live_stream.py): 202 bağlantı
- `core.logger` (core/logger.py): 98 bağlantı
- `routers.market_router` (routers/market_router.py): 90 bağlantı
- `services.order_router` (services/order_router.py): 88 bağlantı
- `core.config` (core/config.py): 81 bağlantı
- `main` (main.py): 77 bağlantı
- `services.engine.darwin_arena_rotation` (services/engine/darwin_arena_rotation.py): 77 bağlantı
- `services.engine.runway_lab` (services/engine/runway_lab.py): 74 bağlantı
- `core.markets` (core/markets.py): 71 bağlantı
- `services.engine.auto_runner` (services/engine/auto_runner.py): 68 bağlantı
- `routers.engine_router` (routers/engine_router.py): 67 bağlantı
- `services.risk_engine.market_hours` (services/risk_engine/market_hours.py): 67 bağlantı
- `services.data_ingestion.tradingview_live_client` (services/data_ingestion/tradingview_live_client.py): 63 bağlantı
- `services.engine.telegram_ai_agent` (services/engine/telegram_ai_agent.py): 60 bağlantı
- `tests.scen_chaos` (tests/scen_chaos.py): 57 bağlantı
- `services.broker.factory` (services/broker/factory.py): 56 bağlantı
- `routers.analytics_router` (routers/analytics_router.py): 53 bağlantı
- `services.engine.asset_advisor` (services/engine/asset_advisor.py): 53 bağlantı
- `tests.scen_nasdaq` (tests/scen_nasdaq.py): 53 bağlantı
- `services.engine.rank_variant_tournament` (services/engine/rank_variant_tournament.py): 52 bağlantı

## En çok çağrılan adlar (ilk 20)

- `ok`: 45 çağrı kenarı
- `main`: 30 çağrı kenarı
- `_f`: 15 çağrı kenarı
- `mk`: 15 çağrı kenarı
- `row`: 15 çağrı kenarı
- `APIRouter`: 14 çağrı kenarı
- `get_broker`: 11 çağrı kenarı
- `get_profile`: 10 çağrı kenarı
- `_num`: 9 çağrı kenarı
- `WebhookSignal`: 8 çağrı kenarı
- `classify_market`: 7 çağrı kenarı
- `HTTPException`: 7 çağrı kenarı
- `fmt`: 7 çağrı kenarı
- `_atomic_write`: 7 çağrı kenarı
- `evaluate`: 7 çağrı kenarı
- `signals_of`: 7 çağrı kenarı
- `arg`: 7 çağrı kenarı
- `finalize_levels`: 6 çağrı kenarı
- `required_t`: 6 çağrı kenarı
- `verdict`: 6 çağrı kenarı

## Belirsiz kenarlar (AMBIGUOUS, ilk 15)

- `services.engine.darwin_arena_rotation` -> `tools.mtf_walkforward|tools.signal_timing_study` (calls:pct)
- `services.engine.market_sniffer` -> `services.broker.tr_backup_stop|tools.board_backtest|tools.surge_train_study` (calls:fmt)
- `services.engine.rank_variant_tournament` -> `tests.test_rank_variant_tournament|tools.nasdaq_fresh_check` (calls:fetch)
- `services.engine.runway_lab` -> `services.engine.learned_params|tools.atlas_walkforward|tools.early_catch_backtest|tools.late_gate_study` (calls:get)
- `services.risk_engine.reversal_engine` -> `services.engine.decision_trace|services.engine.dynamic_bands|services.engine.early_signal|services.engine.flash_lane|services.engine.initiative_ledger|services.engine.macro_event_radar|services.engine.mtf_evidence` (calls:_num)
- `tests.scen_nasdaq` -> `tests.test_dynamic_exit|tests.test_learning_loop|tests.test_router_live_matrix|tests.test_scenario_playbook|tests.test_xr_protect` (calls:run)
- `tests.test_autonomous_scope` -> `tools.late_gate_study|tools.mtf_research|tools.surge_classifier_study` (calls:build)
- `tests.test_autonomous_scope` -> `tests.scen_chaos|tests.test_arena_rotation|tests.test_board_outcome|tests.test_darwin_control|tests.test_env_guard|tests.test_fair_rank|tests.test_router_live_matrix|tests.test_source_scorecard|tests.test_tr_maker_entry` (calls:mk)
- `tests.test_darwin_control` -> `tools.late_gate_study|tools.mtf_research|tools.surge_classifier_study` (calls:build)
- `tests.test_dynamic_exit` -> `tests.test_honest_orders|tests.test_tr_backup_stop` (calls:mkpos)
- `tests.test_learning_loop` -> `tests.test_board_outcome|tests.test_late_gate` (calls:picks)
- `tests.test_loss_guard` -> `services.broker.tr_backup_stop|tools.board_backtest|tools.surge_train_study` (calls:fmt)
- `tests.test_loss_guard` -> `tests.scen_chaos|tests.test_arena_rotation|tests.test_board_outcome|tests.test_darwin_control|tests.test_env_guard|tests.test_fair_rank|tests.test_router_live_matrix|tests.test_source_scorecard|tests.test_tr_maker_entry` (calls:mk)
- `tests.test_market_lab` -> `services.broker.tr_backup_stop|tools.board_backtest|tools.surge_train_study` (calls:fmt)
- `tests.test_rise_missed` -> `services.engine.council_telegram_report|services.engine.darwin_arena_rotation|services.engine.darwin_control|services.engine.dynamic_bands|services.engine.history_cleaner|services.engine.horizon_book|services.engine.late_gate|services.engine.opportunity_pipeline|services.engine.rank_variant_tournament|services.engine.strategy_tournament|services.engine.surge_radar|services.engine.telegram_digest|services.engine.thesis_ledger|services.risk_engine.dynamic_exit` (calls:_f)
