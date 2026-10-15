@echo off
echo ===================================================
echo [1/4] KODLAR PAKETLENIYOR (Gereksiz dosyalar haric)...
echo ===================================================
tar -cf deploy.tar --exclude=".venv" --exclude="__pycache__" --exclude=".git" --exclude="*.log" --exclude="*.db" --exclude="experience_memory.json" --exclude="data/shadow_*.json" --exclude="data/darwin_*.json" --exclude="data/feature_panel.json" --exclude="data/market_clock.json" --exclude="data/event_reactions.json" --exclude="data/council_report_state.json" --exclude="data/backups" --exclude="scratch/darwin_arena" * .env .agents

echo ===================================================
echo [2/4] PAKET VPS'E (GOOGLE CLOUD) GONDERILIYOR...
echo ===================================================
call gcloud.cmd compute scp deploy.tar instance-20261003-182635:/home/ASUS/deploy.tar --zone=europe-west4-a --project=tolgakodaman --tunnel-through-iap

echo ===================================================
echo [3/4] VPS UZERINDE DOSYALAR ACILIYOR VE BOT YENIDEN BASLATILIYOR...
echo ===================================================
call gcloud.cmd compute ssh instance-20261003-182635 --zone=europe-west4-a --project=tolgakodaman --tunnel-through-iap --command="tar -xf /home/ASUS/deploy.tar -C /home/ASUS/tradingview-webhook-bot && rm /home/ASUS/deploy.tar && cd /home/ASUS/tradingview-webhook-bot && source .venv/bin/activate && (pm2 delete darwin-monitor || true) && pm2 restart tv-bot --update-env && (pm2 restart telegram-bot || pm2 start services/engine/telegram_ai_agent.py --name telegram-bot --interpreter .venv/bin/python) && (pm2 delete wss-daemon || true) && pm2 start services/data_ingestion/wss_xray_daemon.py --name wss-daemon --interpreter .venv/bin/python && pm2 ls"


echo ===================================================
echo [4/4] TEMIZLIK YAPILIYOR...
echo ===================================================
del deploy.tar

echo ===================================================
echo BASARILI! YENI KODLAR CANLIYA ALINDI VE BOT KESINTISIZ DEVAM EDIYOR.
echo ===================================================
