import logging
import os
from logging.handlers import RotatingFileHandler

# trade.log tek dosyada sınırsız büyüyordu (17 Ekim: 4,66 GB, günde ~150 MB). Döndürme: 50 MB x 5 yedek (sudo/logrotate gerekmez).
LOG_MAX_BYTES = 50 * 1024 * 1024
LOG_BACKUPS = 5

def setup_logger():
    os.makedirs("logs", exist_ok=True)
    logger = logging.getLogger("bot_logger")
    logger.setLevel(logging.INFO)

    if not logger.handlers:
        # Windows'ta birden çok süreç aynı dosyayı açınca döndürme WinError 32 verir: yerelde eski davranış (döndürmesiz).
        # VPS (Linux) süreçleri döndürür; birden çok süreç olduğundan kayma en fazla birkaç satırdır (tanı logu, durum değil).
        if os.name == "nt":
            file_handler = logging.FileHandler("logs/trade.log", encoding="utf-8")
        else:
            file_handler = RotatingFileHandler("logs/trade.log", maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8")
        formatter = logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

        # Stream handler
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        logger.addHandler(stream_handler)

    return logger

logger = setup_logger()
