@echo off
echo ===================================================
echo [1/4] KODLAR PAKETLENIYOR (Gereksiz dosyalar haric)...
echo ===================================================
tar -cf deploy.tar --exclude=".venv" --exclude="__pycache__" --exclude=".git" --exclude="*.log" --exclude="*.db" --exclude="*.mp3" --exclude="_yedek_orijinal" --exclude="experience_memory.json" --exclude="data/shadow_*.json" --exclude="data/darwin_*.json" --exclude="data/feature_panel.json" --exclude="data/board_*.jsonl" --exclude="data/price_history.json" --exclude="data/persistence_state.json" --exclude="data/wall_cache.json" --exclude="data/squeeze_history.json" --exclude="data/missed_risers.json" --exclude="services/data_ingestion/wss_xray_cache.json" --exclude="data/learned_*.json" --exclude="data/market_clock.json" --exclude="data/event_reactions.json" --exclude="data/council_report_state.json" --exclude="data/scenario_playbook_state.json" --exclude="data/nasdaq_rth_rank.json" --exclude="data/telegram_digest_state.json" --exclude="data/rank_variant_tournament.json" --exclude="data/board_label_cache.json" --exclude="consecutive_loss_state.json" --exclude="risk_mode_state.json" --exclude="trading_mode_state.json" --exclude="data/backups" --exclude="data/dynamic_thresholds.json" --exclude="data/source_scorecard.json" --exclude="data/pending_decisions.json" --exclude="data/tr_fill_log.jsonl" --exclude="data/scale_arms.json" --exclude="data/behavior_atlas.json" --exclude="data/runway_lab.json" --exclude="data/runway_radar.json" --exclude="data/*.jsonl" --exclude="data/horizon_book.json" --exclude="data/llm_usage.json" --exclude="scratch" --exclude="ml_training_data.json" --exclude="pending_trades.json" * .agents

echo ===================================================
echo [2/4] PAKET VPS'E (GOOGLE CLOUD) GONDERILIYOR...
echo ===================================================
call gcloud.cmd compute scp deploy.tar instance-20261003-182635:/home/ASUS/deploy.tar --zone=europe-west4-a --project=tolgakodaman --tunnel-through-iap

echo ===================================================
echo [3/4] VPS UZERINDE DOSYALAR ACILIYOR VE BOT YENIDEN BASLATILIYOR...
echo ===================================================
call gcloud.cmd compute ssh instance-20261003-182635 --zone=europe-west4-a --project=tolgakodaman --tunnel-through-iap --command="cd /home/ASUS/tradingview-webhook-bot && OLDW=$(md5sum services/data_ingestion/wss_xray_daemon.py 2>/dev/null | cut -d' ' -f1) && tar -xf /home/ASUS/deploy.tar -C /home/ASUS/tradingview-webhook-bot && rm /home/ASUS/deploy.tar && source .venv/bin/activate && NEWW=$(md5sum services/data_ingestion/wss_xray_daemon.py | cut -d' ' -f1) && (pm2 delete darwin-monitor || true) && pm2 restart tv-bot --update-env && (pm2 restart telegram-bot || pm2 start services/engine/telegram_ai_agent.py --name telegram-bot --interpreter .venv/bin/python) && (if [ x$OLDW != x$NEWW ] || ! pm2 describe wss-daemon > /dev/null 2>&1; then (pm2 delete wss-daemon || true); pm2 start services/data_ingestion/wss_xray_daemon.py --name wss-daemon --interpreter .venv/bin/python; else echo WSS-DAEMON-KORUNDU; fi) && pm2 ls"


echo ===================================================
echo [4/4] TEMIZLIK YAPILIYOR...
echo ===================================================
del deploy.tar

echo ===================================================
echo BASARILI! YENI KODLAR CANLIYA ALINDI VE BOT KESINTISIZ DEVAM EDIYOR.
echo ===================================================
