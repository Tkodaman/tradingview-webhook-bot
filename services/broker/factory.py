from typing import Optional
from core.logger import logger
from services.broker.base import BaseBroker

# Broker singletons — paper ve live için ayrı instance
_alpaca_paper_instance = None
_alpaca_live_instance = None
_binance_paper_instance = None
_binance_live_instance = None
_binance_global_instance = None

def get_broker(broker_name: str = "ALPACA", paper: Optional[bool] = None) -> BaseBroker:
    """
    Factory function to get the appropriate broker bridge instance.
    Paper ve Live modları birbirinden izole tutulur — mod geçişinde
    yanlış broker kullanılması önlenir.

    paper=None  -> ayarlardan TEK KARARLA çözülür (settings.alpaca_paper / settings.binance_paper).
    (Eski varsayılan paper=True idi: `get_broker(name)` çağıran ~8 yer LIVE modda bile PAPER hesabı
     kullanıyordu; ör. trailing-stop güncellemeleri paper hesaba gidip canlı emri hiç güncellemiyordu.)
    """
    from core.config import settings
    broker_name = broker_name.upper()
    if paper is None:
        paper = settings.binance_paper if broker_name == "BINANCE" else settings.alpaca_paper
    global _alpaca_paper_instance, _alpaca_live_instance
    global _binance_paper_instance, _binance_live_instance

    if broker_name == "ALPACA":
        from services.broker.alpaca_bridge import AlpacaBroker
        if paper:
            if _alpaca_paper_instance is None:
                logger.info("[BROKER FACTORY] AlpacaBroker PAPER instance oluşturuldu.")
                _alpaca_paper_instance = AlpacaBroker(paper=True)
            return _alpaca_paper_instance
        else:
            if _alpaca_live_instance is None:
                logger.info("[BROKER FACTORY] AlpacaBroker LIVE instance oluşturuldu.")
                _alpaca_live_instance = AlpacaBroker(paper=False)
            return _alpaca_live_instance
    elif broker_name == "BINANCE_GLOBAL":
        # Global Binance: TR'den BAĞIMSIZ örnek (kendi anahtarı); yalnız gerçek hesap (kâğıt kripto iç defterdedir)
        global _binance_global_instance
        if _binance_global_instance is None:
            from services.broker.binance_bridge import BinanceBroker
            logger.info("[BROKER FACTORY] BinanceBroker GLOBAL instance oluşturuldu.")
            _binance_global_instance = BinanceBroker(paper=False, venue="GLOBAL")
        return _binance_global_instance
    elif broker_name == "BINANCE":
        from services.broker.binance_bridge import BinanceBroker
        # Binance TR'de testnet yok: crypto_live_override=True (varsayılan, kullanıcının HYBRID kararı) iken
        # TR her zaman canlıdır; False yapılırsa PAPER modda gerçekten simülasyona düşer.
        is_live = (not paper) or (bool(getattr(settings, "binance_is_tr", False)) and bool(settings.crypto_live_override))
        if not is_live:
            if _binance_paper_instance is None:
                logger.info("[BROKER FACTORY] BinanceBroker PAPER (Testnet) instance oluşturuldu.")
                _binance_paper_instance = BinanceBroker(paper=True)
            return _binance_paper_instance
        else:
            if _binance_live_instance is None:
                logger.info("[BROKER FACTORY] BinanceBroker LIVE instance oluşturuldu.")
                _binance_live_instance = BinanceBroker(paper=False)
            return _binance_live_instance
    else:
        logger.error(f"Broker {broker_name} desteklenmiyor.")
        return None
