"""
Canlı Piyasa Fiyat Akışı ve Canlı Pozisyon Yöneticisi
- Başlangıç Kasa Bakiyesi: $1,000.00 (Sınırlandı ve Kesinleşti)
- Finansal Muhasebe Eşitliği: Net Kasa Değeri = Serbest Nakit + Açık Teminat + Anlık PnL - Komisyonlar
- Kesin Bütçe Limiti: Serbest Nakit Yetersizse Pozisyon Açılmaz (Maks 10 Pozisyon x $100)
- Alpaca Doğrusal Komisyon Hesabı: SEC ($0.0000278), FINRA TAF ($0.000166/share), Crypto (%0.15) ve Slippage (%0.08)
"""

import time
import random
import json
import os
from typing import List, Dict, Any, Optional, Union
from pydantic import BaseModel, Field
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from core.logger import logger
from services.data_ingestion.tradingview_live_client import tradingview_live_client
from services.risk_engine.market_hours import market_hours_validator
from services.engine.advanced_analytics import advanced_analytics_engine

TRT = ZoneInfo("Europe/Istanbul")

from core.database import db_manager
from core.config import settings

def _base_of(symbol: str) -> str:
    """BTC_TRY / BTCTRY / BTCUSDT / BTC/USD -> BTC (kuote ne olursa olsun taban varlık)."""
    x = str(symbol).upper().replace("_", "").replace("/", "").replace("-", "")
    for q in ("USDT", "USDC", "FDUSD", "BUSD", "TUSD", "TRY", "USD"):
        if x.endswith(q) and len(x) > len(q):
            return x[: -len(q)]
    return x


def recent_close_blocks_adoption(now: float, closed_at: float, window_s: float = 600.0) -> bool:
    """SAF: az önce (window_s) GERÇEK satılan varlık yeniden sahiplenilmez (bayat bakiye anlık görüntüsü / satıştan kalan toz)."""
    return closed_at > 0 and (now - closed_at) < window_s


def closed_guard_active(now: float, closed_ts: float, window_s: float = 86400.0) -> bool:
    """SAF: kapanış kaydı pencere içindeyse yeniden sahiplenmeyi engeller. closed_ts bilinmiyorsa (0) ENGELLEMEZ: kayıt kanıtı yoksa
    gerçek borsa bakiyesi yönetimsiz bırakılmaz."""
    return closed_ts > 0 and (now - closed_ts) < window_s


def is_phantom_tr_record(local_qty: float, exchange_qty: float, age_s: float, account_ok: bool,
                         min_age_s: float = 120.0, frac: float = 0.05) -> bool:
    """SAF: sahiplenilmiş TR kaydı hayalet mi? Yalnız hesap yanıtı gerçekten dolu geldiyse (account_ok) ve borsadaki miktar yerel miktarın
    %frac'inin altındaysa ve kayıt yeterince eskiyse. API hatasında bakiyeler boş döner: account_ok False -> asla hayalet sayılmaz."""
    return bool(account_ok and age_s > min_age_s and local_qty > 0 and exchange_qty < frac * local_qty)



# TP1 KURALI (kullanıcı kararı 2026-10-15): pozisyon hedefe (TP1) değince %55 satılır, kalan %45 R-birimli iz sürücüyle koşar (önce %80/%20 idi; kullanıcı %55/%45'e çekti).
# Pozisyon başına `tp1_frac` ile değiştirilebilir. 0 / None yapılırsa eski davranış (TP'de %50 moonbag + +1R kademesi) döner.
TP1_FRAC = 0.55

SHADOW_MAX_HOLD_MIN = 24 * 60          # gölge arena pozisyonu en fazla 24 saat açık kalır


def _shadow_age_min(pos) -> int:
    """Gölge pozisyonun yaşı (dk). opened_at 'YYYY-MM-DD HH:MM UTC' veya ISO; okunamazsa 0."""
    try:
        oa = getattr(pos, "opened_at", None)
        if not oa:
            return 0
        if "UTC" in oa:
            dt = datetime.strptime(oa.replace(" UTC", ""), "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
        else:
            dt = datetime.fromisoformat(oa)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        return int((datetime.now(timezone.utc) - dt).total_seconds() / 60)
    except Exception:
        return 0



def _time_stop_eligible(pos) -> bool:
    """Ölü-para zaman stopu YALNIZ otonom KÂĞIT defter pozisyonlarına uygulanır. Gölge arena (kendi 24 sa kuralı var), gerçek TR
    (tr_live / BinanceTR / sahiplenilen), elle açılan ve gerçek-para (is_paper=False) pozisyonlar ASLA bu kuralla satılmaz.
    (Blok eskiden tarih ayrıştırma hatasıyla hiç çalışmıyordu; açılırken gerçek pozisyonları da kapsamasın diye daraltıldı.)"""
    return (str(getattr(pos, "status", "")) == "OPEN" and bool(getattr(pos, "is_paper", False))
            and not getattr(pos, "tr_live", False) and not getattr(pos, "is_binance_tr", False)
            and getattr(pos, "source", "OTONOM") == "OTONOM" and not getattr(pos, "is_manual", False))

def _is_real_pos(pos) -> bool:
    """GERÇEK para pozisyonu: kâğıt/gölge değil (Binance TR elle sahiplenilen X_TRY ya da botun tr_live girişi)."""
    return (not bool(getattr(pos, "is_paper", False)) and not str(getattr(pos, "id", "")).startswith("SHADOW")
            and (bool(getattr(pos, "is_binance_tr", False)) or bool(getattr(pos, "tr_live", False))))


RANGE_REFRESH_S = 24 * 3600.0

TR_TIME_STOP_MAX_PROGRESS = 0.25     # zirve, hedefe giden yolun %25'ine varmadıysa 'tez işlemiyor'


def real_time_stop_reason(pos, price: float, age_min: float, max_hours: float) -> Optional[str]:
    """GERÇEK TR pozisyonu için güvenlik zaman stopu (kullanıcı onayı 17 Eki). Süre doldu VE tez işlemedi ise neden metni, yoksa None.
    Dokunulmayanlar ('sağlıklı/kârdaki pozisyonu zamanla kesme' doktrini): kâr kilidi (SL girişte/üstünde), iz sürücü, moonbag alınmış,
    hedefe yolun %25'inden fazlasına varmış. Ölçülemeyen her girdi (yaş, hedef, fiyat) -> None: belirsizlikte satılmaz."""
    if max_hours <= 0 or not _is_real_pos(pos) or str(getattr(pos, "status", "")) != "OPEN" or getattr(pos, "side", "BUY") != "BUY":
        return None
    if age_min <= 0 or age_min < max_hours * 60.0:
        return None
    e, tp, sl = float(pos.entry_price or 0), float(pos.target_profit_price or 0), float(pos.stop_loss_price or 0)
    if e <= 0 or price <= 0 or tp <= e:
        return None
    if getattr(pos, "trailing_stop_activated", False) or getattr(pos, "partial_profit_taken", False) or (sl >= e):
        return None
    peak = max(float(getattr(pos, "highest_price_seen", 0) or 0), price, e)
    prog = (peak - e) / (tp - e)
    if prog >= TR_TIME_STOP_MAX_PROGRESS:
        return None
    return f"{age_min / 60.0:.0f} sa doldu, zirve hedefe yolun %{prog * 100:.0f}'ine vardı (eşik %{TR_TIME_STOP_MAX_PROGRESS * 100:.0f}), kâr kilidi yok"


def range_reset(pos, price: float, ranges: Dict[str, Any], now: float) -> Optional[Dict[str, Any]]:
    """MENZİL STOPU (kullanıcı onayı 17 Eki): gerçek pozisyonda SL/TP günde bir varlığın KENDİ dönemsel aralığından (Davranış Atlası:
    ADR14 + 6 sa MAE) yeniden kurulur; genişleyebilir ya da daralabilir. Kâr kilidi / iz sürücü devredeyse SL'ye dokunulmaz (kâr
    korunur); stop fiyata yapışık konmaz; moonbag alındıysa TP'ye dokunulmaz. Dönen: değişiklik özeti ya da None."""
    e = float(pos.entry_price or 0)
    if e <= 0 or price <= 0 or not ranges:
        return None
    if now - float(getattr(pos, "range_ts", 0.0) or 0.0) < RANGE_REFRESH_S:
        return None
    pos.range_ts = now
    out = {"old_sl": pos.stop_loss_price, "old_tp": pos.target_profit_price, "sl_pct": ranges["sl_pct"], "tp_pct": ranges["tp_pct"]}
    locked = (float(pos.stop_loss_price or 0) >= e or getattr(pos, "trailing_stop_activated", False)
              or getattr(pos, "break_even_activated", False))
    new_sl = round(e * (1.0 - float(ranges["sl_pct"]) / 100.0), 8)
    new_tp = round(e * (1.0 + float(ranges["tp_pct"]) / 100.0), 8)
    changed = False
    if not locked and new_sl < price * 0.995 and abs(new_sl - float(pos.stop_loss_price or 0)) > e * 1e-4:
        pos.stop_loss_price = new_sl
        pos.dx_init_sl = new_sl
        changed = True
    if not getattr(pos, "partial_profit_taken", False) and new_tp > price * 1.003 and abs(new_tp - float(pos.target_profit_price or 0)) > e * 1e-4:
        pos.target_profit_price = new_tp
        pos.dx_init_tp = new_tp
        changed = True
    out.update(new_sl=pos.stop_loss_price, new_tp=pos.target_profit_price, locked=locked, changed=changed)
    return out


import threading
_BACKUP_STOP_LOCK = threading.RLock()   # yedek borsa stopu: zamanlayıcı thread'i ile fiyat döngüsünün kapanışı aynı anda emir kurmasın/iptal etmesin


def _release_backup_stop(pos, broker) -> Dict[str, Any]:
    """Botun satışından önce yedek borsa stopunu kaldır (bkz. tr_backup_stop.release). Yedek emir yoksa 'none'."""
    if not getattr(pos, "backup_stop_order_id", None) or not getattr(broker, "is_tr", False):
        return {"state": "none"}
    from services.broker import tr_backup_stop
    try:
        with _BACKUP_STOP_LOCK:
            return tr_backup_stop.release(broker.client, pos)
    except Exception as e:
        logger.error(f"[YEDEK STOP] {pos.symbol} serbest bırakma hatası: {e}")
        return {"state": "error", "error": str(e)}


# Pozisyon broker'da zaten kapanmış: close_position broker'a ikinci bir kapatma emri GÖNDERMEZ.
BROKER_ALREADY_CLOSED = frozenset({"CLOSED_OFFLINE_SYNC", "CLOSED_BY_BROKER_TP_SL_OR_MANUAL"})


def _sim_crypto(pos) -> bool:
    """Kâğıt (simülasyon) kripto pozisyonu mu? Bu tür pozisyonda HİÇBİR broker çağrısı yapılmaz: aynı sembolde
    gerçek bir Binance bakiyesi varsa onu satmak/güncellemek olur."""
    return getattr(pos, "market", "") == "CRYPTO" and bool(getattr(pos, "is_paper", False))


class ActivePosition(BaseModel):
    id: str
    symbol: str
    market: str
    side: str  # BUY / SELL
    entry_price: float
    current_price: float
    quantity: float
    nominal_value: float
    target_profit_price: float
    stop_loss_price: float
    break_even_trigger_price: float
    break_even_activated: bool = False
    partial_profit_taken: bool = False
    highest_price_seen: float = 0.0
    trailing_stop_activated: bool = False
    unrealized_pnl: float = 0.0
    unrealized_pnl_pct: float = 0.0
    opened_at: str
    commission_fees: float = 0.0
    status: str = "OPEN"  # OPEN, CLOSED_TP, CLOSED_SL, CLOSED_MANUAL, CLOSED_TRAILING, CLOSED_EARLY
    atr_value: float = 0.0
    use_chandelier_exit: bool = False
    capital_allocated: float = 0.0  # Pozisyon için ayrılan sermaye ($)
    broker_order_id: Optional[Union[str, int]] = None
    confidence_score: Optional[float] = None
    entry_indicators: Dict[str, Any] = Field(default_factory=dict)
    source: str = "OTONOM"  # MANUEL veya OTONOM
    tr_live: bool = False   # Botun KENDİ gerçek Binance TR girişi (tr_live_gate): ayrı bütçe/kota, kâğıt defterden bağımsız
    is_paper: bool = False  # Sanal işlem bayrağı
    sl_hit_timestamp: float = 0.0  # Wick-Shield iğne koruması zaman damgası
    broker: str = "ALPACA"
    broker_badge: str = "🦙 Alpaca"
    is_binance_tr: bool = False
    currency: str = "USD"
    currency_symbol: str = "$"
    # Binance TR YEDEK borsa stop emri (services/broker/tr_backup_stop.py): fiyat TRY, miktar borsaya konan adet
    backup_stop_order_id: Optional[Union[str, int]] = None
    backup_stop_price: float = 0.0
    backup_stop_qty: float = 0.0
    backup_stop_scale: float = 1.0
    backup_stop_ts: float = 0.0
    backup_stop_error: Optional[str] = None
    model_config = {"extra": "allow"}

class LiveTradeManager:
    def __init__(self):
        self.initial_capital: float = min(float(settings.base_portfolio_size), 5000.0)
        self.realized_pnl: float = 0.0               # Gerçekleşen Toplam Net Kâr/Zarar (USD)
        self.realized_pnl_try: float = 0.0           # TRY kotalı (Binance TR) gerçekleşen PnL: USD'ye çıplak EKLENMEZ
        self.usdtry_rate: float = 0.0               # son GERÇEK USDT/TRY (broker ticker); yoksa TRY PnL USD'ye çevrilmez
        self.usdtry_ts: float = 0.0
        self.total_commissions_paid: float = 0.0    # Ödenen Toplam Komisyon ve Kesintiler
        self.positions: Dict[str, ActivePosition] = {}
        self.shadow_positions: Dict[str, ActivePosition] = {}
        self.market_ticks: Dict[str, Any] = {}              # Son zenginleştirilmiş tick görüntüsü (arena sıralaması okur)
        self.trade_history: List[Dict[str, Any]] = []
        self.daily_stats: Dict[str, Dict[str, float]] = {} # Günlük İstatistikler
        self.cooldown_list: Dict[str, float] = {}          # Senaryo 4: İntikam Karantinası (Cooldown)
        # 27 Eki: GERÇEK pozisyon (borsada satılan) kapanınca taban varlık -> kapanış zamanı. Borsa bakiye anlık görüntüsü satıştan ÖNCE alınmışsa
        # senkron aynı bakiyeyi 'yeni pozisyon' diye yeniden sahipleniyordu (XRP_TRY: satış doldu 09:10:39, hayalet kayıt 09:10:46).
        self.recent_real_close: Dict[str, float] = {}
        self.shadow_cooldown: Dict[str, float] = {}        # Gölge Arena Varlık Dinlenme / Karantina Süresi
        self.is_macro_standby: bool = False
        self.macro_standby_reason: str = ""
        self.auto_trade_enabled: bool = False  # YZ tam otonom al-sat tetikleyicisi
        self.last_autonomous_check: float = 0.0
        self.is_paused: bool = False
        self.pause_reason: str = ""
        self.auto_resume_reconciler: bool = False

        # Canlı Fiyat Havuzu (Sıfır Sahte Veri)
        self.market_prices: Dict[str, Dict[str, Any]] = {}

        self.load_state()
        self.sync_with_broker()

    def _pnl_to_usd(self, pos, amount: float) -> float:
        """TRY kotalı pozisyonun PnL'i USD cüzdana ÇIPLAK eklenmez (eskiden -40.593 TRY, -40.593 USD gibi yazılıp bakiyeyi/risk
        limitlerini bozuyordu). Gerçek USDT/TRY (<1 saat) varsa çevrilir; yoksa USD'ye 0 yazılır, TRY ayrı tutulur."""
        if str(getattr(pos, "currency", "USD")).upper() != "TRY":
            return amount
        if self.usdtry_rate > 0 and time.time() - self.usdtry_ts <= 3600:
            return round(amount / self.usdtry_rate, 2)
        self.realized_pnl_try = round(self.realized_pnl_try + amount, 2)
        logger.warning(f"[TRY PnL] {pos.symbol}: güncel USDT/TRY yok, {amount} TRY ayrı defterde tutuldu (USD'ye eklenmedi).")
        return 0.0

    @staticmethod
    def _infer_close_reason(pos) -> str:
        """Bekleyen kapatmanın özgün nedeni kayıpsa, güncel fiyatın SL/TP'ye göre konumundan çıkar (CLOSED_* ile başlar)."""
        try:
            px = float(pos.current_price)
            sl, tp = float(pos.stop_loss_price or 0), float(pos.target_profit_price or 0)
            if pos.side == "BUY":
                if sl > 0 and px <= sl:
                    return "CLOSED_SL"
                if tp > 0 and px >= tp:
                    return "CLOSED_TP"
            else:
                if sl > 0 and px >= sl:
                    return "CLOSED_SL"
                if tp > 0 and px <= tp:
                    return "CLOSED_TP"
        except Exception:
            pass
        return "CLOSED_PENDING_RETRY"

    def _recently_closed(self, symbol: str, within_s: float = 7200.0) -> bool:
        """Aynı sembolde yakın zamanda kapatılmış (kayda geçmiş) pozisyon var mı? Broker'da kuyrukta bekleyen kapatma
        yüzünden pozisyon hâlâ görünüyorsa yeniden içeri alınmaz."""
        base = _base_of(symbol)
        now = time.time()
        for t in self.trade_history[:200]:
            if _base_of(t.get("symbol", "")) != base or str(t.get("reason", "")).startswith("PARTIAL"):
                continue
            try:
                ts = datetime.strptime(str(t.get("closed_at", ""))[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=TRT).timestamp()
            except Exception:
                continue
            if 0 <= now - ts <= within_s:
                return True
        return False

    def _dedupe_synced_positions(self) -> int:
        """Aynı taban varlık için birden fazla AÇIK senkron/Binance-TR kaydı varsa en eskisi kalır, diğerleri
        'CLOSED_DUPLICATE' olur (PnL/geçmiş YAZILMAZ: tek gerçek varlığın hayalet kopyaları)."""
        seen: Dict[str, str] = {}
        n = 0
        for pid, p in sorted(self.positions.items(), key=lambda kv: kv[1].opened_at):
            if p.status != "OPEN" or not (str(pid).startswith(("binance_tr_", "sync_")) or getattr(p, "source", "") == "BINANCE_TR_SYNC"):
                continue
            key = f"{p.market}:{_base_of(p.symbol)}"
            if key in seen:
                p.status = "CLOSED_DUPLICATE"
                n += 1
                logger.warning(f"[KOPYA POZİSYON] {p.symbol} ({pid}) {seen[key]} ile aynı varlık: hayalet kopya kapatıldı (PnL yazılmadı).")
            else:
                seen[key] = pid
        if n:
            self.save_state()
        return n

    def sync_with_db(self):
        # 0. SİSTEM KORUMASI: VPS'e gelen webhookların Leader tarafından anında fark edilmesi için DB'den eksik pozisyonları çek (Anti-Fragile HA Sync)
        try:
            from core.database import db_manager
            data = db_manager.get_store("wallet_state")
            if data and "positions" in data:
                db_positions = data["positions"]
                for pid, pdict in db_positions.items():
                    if pid not in self.positions:
                        self.positions[pid] = ActivePosition(**pdict)
                        logger.info(f"[HA-SYNC] Başka bir node (örn. VPS) tarafından eklenen pozisyon Leader hafızasına çekildi: {pid}")
        except Exception as e:
            logger.error(f"[HA-SYNC] Leader pozisyon senkronizasyon hatası: {e}")

    def sync_with_broker(self):
        from services.engine.ha_manager import ha_manager
        if not ha_manager.is_leader:
            self.load_state()
            return
            
        self.sync_with_db()
        try:
            self._dedupe_synced_positions()
        except Exception as _de:
            logger.error(f"[KOPYA POZİSYON] temizlik hatası: {_de}")

        from services.broker.alpaca_client import alpaca_client
        import time
        
        try:
            # Senaryo 5: Rate Limit veya Market Closed (API 429/Kapanış Hatası) nedeniyle 
            # askıda kalan (PENDING_CLOSE) pozisyonların otonom kuyruk (Queue) üzerinden tekrar denenmesi
            pending_closes = [p for p in self.positions.values() if p.status == "PENDING_CLOSE"]
            for pc in pending_closes:
                logger.info(f"🔄 [EMERGENCY QUEUE] {pc.symbol} için askıda kalan kapatma emri tekrar deneniyor...")
                # Tekrar kapatmayı dene
                # [R10] Neden kaybolmasın: bilinmiyorsa SL/TP seviyesinden çıkarılır. Durum artık 'RETRY_PENDING_CLOSE'
                # değil 'CLOSED_*' ile başlar; aksi halde 'zaten kapandı' korumaları kaydı görmüyor, broker'da kuyrukta
                # bekleyen pozisyon yeniden içeri alınıp İKİNCİ kez kapatılıp loglanıyordu (çifte kayıp).
                self.close_position(pc.id, reason=getattr(pc, "pending_close_reason", "") or self._infer_close_reason(pc))

            broker_positions = []
            
            # 1. Sync Alpaca
            alpaca_pos = alpaca_client.sync_open_positions()
            if alpaca_pos is None:
                logger.warning("Alpaca API pozisyonları okuyamadı (None döndü). Alpaca hayalet temizliği riskli.")
                
            # 2. Sync Binance
            binance_pos = []
            try:
                from services.broker.factory import get_broker
                binance = get_broker("BINANCE")
                b_pos = binance.get_open_positions()
                if b_pos is not None:
                    binance_pos = b_pos
            except Exception as e:
                logger.error(f"[BINANCE SYNC ERROR] {e}")

            active_broker_symbols = set()
            
            # Alpaca Pozisyonlarını Senkronize Et (Lokalde yoksa İÇERİ AKTAR)
            if alpaca_pos is not None:
                for bp in alpaca_pos:
                    raw_sym = bp.get("symbol")
                    asset_class = bp.get("asset_class", "us_equity")
                    
                    # KULLANICI EMRİ: Alpaca'da asla kripto varlık alınmayacak/izlenmeyecek!
                    if asset_class == "crypto":
                        continue
                        
                    qty = abs(float(bp.get("qty", 0)))
                    if qty == 0: continue
                    
                    possible_symbols = [raw_sym]
                            
                    active_broker_symbols.update(possible_symbols)
                    
                    local_pos = next((p for p in self.positions.values() if p.symbol in possible_symbols and p.status in ["OPEN", "PENDING_CLOSE", "PENDING_BROKER"]), None)
                    
                    if not local_pos and self._recently_closed(raw_sym):
                        logger.info(f"[SYNC] {raw_sym} yakın zamanda kapatıldı (broker'da kapatma emri kuyrukta olabilir): yeniden içeri alınmadı.")
                        continue
                    if not local_pos:
                        sym = possible_symbols[-1] if (asset_class == "crypto" and len(possible_symbols) > 1) else raw_sym
                        market = "CRYPTO" if asset_class == "crypto" or raw_sym.endswith("USDT") or raw_sym.endswith("USD") else "NASDAQ"
                        entry_price = float(bp.get("avg_entry_price", 0))
                        current_price = float(bp.get("current_price", entry_price))
                        side = "BUY" if float(bp.get("qty", 0)) > 0 else "SELL"
                        
                        tp_margin = 0.10
                        sl_margin = 0.05
                        be_margin = 0.03
                            
                        tp_price = entry_price * (1 + tp_margin) if side == "BUY" else entry_price * (1 - tp_margin)
                        sl_price = entry_price * (1 - sl_margin) if side == "BUY" else entry_price * (1 + sl_margin)
                        be_price = entry_price * (1 + be_margin) if side == "BUY" else entry_price * (1 - be_margin)
                        
                        pos = ActivePosition(
                            id=f"sync_{int(time.time())}_{sym}",
                            symbol=sym,
                            market=market,
                            side=side,
                            entry_price=entry_price,
                            current_price=current_price,
                            quantity=qty,
                            nominal_value=entry_price * qty,
                            target_profit_price=tp_price,
                            stop_loss_price=sl_price,
                            break_even_trigger_price=be_price,
                            opened_at=datetime.now(timezone.utc).isoformat(),
                            unrealized_pnl=float(bp.get("unrealized_pl", 0)),
                            unrealized_pnl_pct=float(bp.get("unrealized_plpc", 0)) * 100
                        )
                        self.positions[pos.id] = pos
                        logger.info(f"[SYNC] {sym} lokalde yok, Alpaca broker'dan eklendi.")
                    else:
                        real_entry_price = float(bp.get("avg_entry_price", 0))
                        if real_entry_price > 0:
                            local_pos.entry_price = real_entry_price
                            local_pos.quantity = qty
                            local_pos.nominal_value = real_entry_price * qty
                            
            # Binance Pozisyonlarını Senkronize Et
            _usdtry = 0.0
            try:
                _bb = get_broker("BINANCE")
                _pc = getattr(_bb, "public_client", None) or getattr(_bb, "client", None)
                if _pc is not None and binance_pos:
                    _usdtry = float(_pc.get_symbol_ticker(symbol="USDTTRY").get("price", 0) or 0)
                    if _usdtry > 0:
                        self.usdtry_rate, self.usdtry_ts = _usdtry, time.time()
            except Exception:
                _usdtry = 0.0
            if binance_pos is not None:
                for bp in binance_pos:
                    raw_sym = bp.get("symbol")
                    qty = abs(float(bp.get("qty", 0)))
                    if qty <= 0.0001: continue
                    
                    # Döngüsel hayalet açılış önlemi: Karantinadaki varlıkları tekrar içeri alma
                    _b_asset = _base_of(raw_sym)
                    if any(_base_of(k) == _b_asset and time.time() < v for k, v in list(self.cooldown_list.items())):
                        continue
                    
                    # DÖNGÜSEL SL VE TEKRARLI KAPANMA KORUMASI (NEAR vb.):
                    # Eğer bu varlık bot tarafından zaten kapatılmışsa (CLOSED_SL, CLOSED_TP vb.),
                    # cüzdanda spot bakiye dursa dahi TEKRAR TEKRAR yeni pozisyon açıp SL döngüsüne sokma!
                    # KÂĞIT kapanışlar sayılmaz: kâğıt defterde işlem gören bir varlığın GERÇEK bakiyesi (ör. kullanıcının elle aldığı)
                    # sonsuza dek yönetimsiz kalmasın. Geçmiş satırında is_paper yok; pos_id ile pozisyon kaydından okunur.
                    def _hist_paper(_t):
                        _p = self.positions.get(_t.get("pos_id"))
                        return bool(getattr(_p, "is_paper", False)) if _p is not None else False
                    # 27 Eki: bu iki koruma SÜRESİZDİ -> borsada kalan/yeniden alınan bakiye (DYDX_TRY: kayıt 25 Eki CLOSED_SL_BORSA, borsada 1.221 adet
                    # ≈ 6.390 TRY) sonsuza dek stopsuz/yönetimsiz kaldı. Artık yalnız SON 24 SAAT içindeki kapanışlar engeller (stop döngüsü korunur).
                    _now_ts = time.time()

                    def _close_ts(_t) -> float:
                        try:
                            return datetime.strptime(str(_t.get("closed_at", "")), "%Y-%m-%d %H:%M:%S").replace(tzinfo=TRT).timestamp()
                        except Exception:
                            return 0.0

                    def _hist_close_ts_of(_pid) -> float:
                        return max([_close_ts(_t) for _t in self.trade_history[:200] if _t.get("pos_id") == _pid] or [0.0])
                    already_closed = any(
                        _base_of(p.symbol) == _b_asset and not getattr(p, "is_paper", False)
                        and (p.status == "RETRY_PENDING_CLOSE"
                             or (str(p.status).startswith("CLOSED") and closed_guard_active(_now_ts, _hist_close_ts_of(p.id))))
                        for p in self.positions.values()
                    )
                    already_in_recent_history = any(
                        _base_of(t.get("symbol", "")) == _b_asset and str(t.get("reason", "")).startswith("CLOSED") and not _hist_paper(t)
                        and closed_guard_active(_now_ts, _close_ts(t))
                        for t in self.trade_history[:50]
                    )
                    if already_closed or already_in_recent_history:
                        continue
                    # Az önce (10 dk) GERÇEK satılan varlık: bakiye anlık görüntüsü bayat olabilir (ya da artık toz kalmıştır) -> yeniden sahiplenme.
                    # Kullanıcı gerçekten yeniden alırsa 10 dk sonra sahiplenilir.
                    if recent_close_blocks_adoption(time.time(), self.recent_real_close.get(_b_asset, 0.0)):
                        continue
                    
                    active_broker_symbols.add(raw_sym)
                    
                    # Taban varlıkla eşle: broker BTC_TRY, yerel BTCUSDT. Tam eşitlik her restart'ta her pozisyonu
                    # iki katına çıkarıyor (TRY fiyatlı "zombi" kopya bütçeyi/kotayı tüketiyordu).
                    # Kâğıt (is_paper) pozisyonlar gerçek borsa bakiyesiyle EŞLEŞTİRİLMEZ: kullanıcı aynı coini elle alırsa kâğıt kaydın
                    # miktarı/girişi gerçek bakiyeyle ezilirdi; gerçek bakiye ayrı bir kayıt olarak yönetime alınır.
                    local_pos = next((p for p in self.positions.values()
                                      if p.market == "CRYPTO" and not getattr(p, "is_paper", False) and _base_of(p.symbol) == _b_asset
                                      and p.status in ["OPEN", "PENDING_CLOSE", "PENDING_BROKER"]), None)
                    
                    if local_pos and getattr(local_pos, "tr_live", False):
                        # Botun kendi gerçek TR girişi: miktar/giriş/para birimi bot kaydıdır (USDT ölçeği, bot miktarı). Borsanın TOPLAM
                        # bakiyesiyle (kullanıcının aynı coindeki elle alınmış payı dahil) EZİLMEZ; para birimi TRY'ye çevrilmez.
                        continue
                    if local_pos:
                        real_entry_price = float(bp.get("avg_entry_price", 0))
                        if real_entry_price > 0:
                            local_pos.entry_price = real_entry_price
                            local_pos.quantity = qty
                            local_pos.nominal_value = real_entry_price * qty
                        
                        # KULLANICI DİREKTİFİ: Binance TR varlığı - Broker ve Para Birimi kesinlikle BinanceTR / TRY (₺)
                        local_pos.broker = "BinanceTR"
                        local_pos.broker_badge = "🇹🇷 BinanceTR"
                        local_pos.is_binance_tr = True
                        local_pos.currency = "TRY"
                        local_pos.currency_symbol = "₺"
                        
                        # KULLANICI DİREKTİFİ: NEAR ve Kripto varlıklar +%2.0 kâra ulaşmadan başa-baş ALINMAZ!
                        # Eğer hatalı/erken başa-baş aktif edilmişse ve fiyat henüz +%2.0'ye ulaşmamışsa düzelt!
                        from services.risk_engine.asset_intelligence import asset_intelligence_engine
                        ai_prof = asset_intelligence_engine.get_asset_profile(raw_sym, "CRYPTO", local_pos.entry_price)
                        local_pos.break_even_trigger_price = ai_prof.be_trigger_price
                        
                        if local_pos.break_even_activated and local_pos.current_price < ai_prof.be_trigger_price:
                            local_pos.break_even_activated = False
                            local_pos.stop_loss_price = ai_prof.stop_loss_price
                            logger.info(f"🔄 [OTONOM DÜZELTME] {raw_sym} henüz +%{ai_prof.min_be_profit_pct} kâr seviyesine ({ai_prof.be_trigger_price} TRY) ulaşmadı. Erken başa-baş kaldırıldı! Yeni Geniş SL: {ai_prof.stop_loss_price} TRY (-%{ai_prof.structural_sl_pct})")
                    else:
                        # KULLANICI EMRİ: Canlı borsada tespit edilen kripto varlık (NEAR_TRY vb.)
                        # otomatik olarak koruma altına alınır ve dinamik TP/SL ile yönetilir!
                        entry_price = float(bp.get("avg_entry_price", 0))
                        current_price = float(bp.get("current_price", 0))
                        
                        # [R10] SAHTE GİRİŞ YOK: Binance spot bakiyesi ortalama maliyet taşımaz. Eskiden NEAR için SABİT 249.40
                        # yazılıyordu: 38 kopya pozisyon bu uydurma girişe göre -%5.1 'zarar' diye kapandı (-40.593 TRY hayalet
                        # kayıp). Artık yönetime alındığı andaki GERÇEK fiyat taban alınır ve kayıt 'tahmini giriş' diye işaretlenir.
                        entry_estimated = entry_price <= 0
                        if entry_price <= 0:
                            entry_price = current_price
                            if entry_price <= 0:
                                logger.warning(f"[BINANCE SYNC] {raw_sym} için fiyat yok: yönetime alınmadı (giriş uydurulmaz).")
                                continue
                        
                        if current_price <= 0:
                            current_price = entry_price
                            
                        # OTONOM VARLIK ZEKASI & BİREYSEL KORUMA PROFİLİ (Kullanıcı Direktifi):
                        # NEAR ve Kripto varlıklar +%2.0 kâra ulaşmadan başa-baş ALINMAZ!
                        # Varlığın erken silkelenmesini (whipsaw) önlemek için nefes alma payı (geniş SL) verilir.
                        from services.risk_engine.asset_intelligence import asset_intelligence_engine
                        ai_prof = asset_intelligence_engine.get_asset_profile(
                            symbol=raw_sym,
                            market="CRYPTO",
                            entry_price=entry_price
                        )
                        
                        # Fiyat henüz tetikleyici seviyenin (+%2.0) altında ise başa-baş AKTİF EDİLMEZ!
                        is_already_be = (current_price >= ai_prof.be_trigger_price) if ai_prof.be_trigger_price > 0 else False
                        assigned_sl = ai_prof.safe_be_stop_price if is_already_be else ai_prof.stop_loss_price
                        
                        new_pos = ActivePosition(
                            id=f"binance_tr_{int(time.time())}_{raw_sym}",
                            symbol=raw_sym,
                            market="CRYPTO",
                            broker="BinanceTR",
                            broker_badge="🇹🇷 BinanceTR",
                            is_binance_tr=True,
                            currency="TRY",
                            currency_symbol="₺",
                            side="BUY",
                            entry_price=entry_price,
                            current_price=current_price,
                            quantity=qty,
                            nominal_value=((entry_price * qty / _usdtry) if _usdtry > 0 else 0.0) if str(raw_sym).upper().endswith("TRY") else entry_price * qty,   # USD bütçesiyle tutarlı (TRY değil)
                            target_profit_price=ai_prof.target_profit_price,
                            stop_loss_price=assigned_sl,
                            break_even_trigger_price=ai_prof.be_trigger_price,
                            break_even_activated=is_already_be,
                            highest_price_seen=max(current_price, entry_price),
                            opened_at=datetime.now(timezone.utc).isoformat(),
                            source="BINANCE_TR_SYNC",
                            is_paper=False,
                            entry_estimated=entry_estimated
                        )
                        self.positions[new_pos.id] = new_pos
                        logger.info(
                            f"🛡️ [BINANCE TR OTONOM ZEKÂ] {raw_sym} ({qty} adet) yönetime alındı! "
                            f"Arketip: {ai_prof.archetype} | Giriş: {entry_price} TRY | "
                            f"Geniş SL: {assigned_sl} TRY (-%{ai_prof.structural_sl_pct}) | "
                            f"Başa-Baş Eşiği: {ai_prof.be_trigger_price} TRY (+%{ai_prof.min_be_profit_pct}) | "
                            f"Hedef TP: {ai_prof.target_profit_price} TRY (+%{ai_prof.target_profit_pct}) | "
                            f"Başa-Baş Aktif: {is_already_be}"
                        )
                        # Bot bu varlık hakkında olumsuz kanıt biliyorsa (karantina/çöküş) kullanıcıya söyler; pozisyona dokunmaz.
                        try:
                            from services.engine.adoption_advisory import advise_adoption
                            advise_adoption(raw_sym, entry_price, assigned_sl)
                        except Exception as _adv_e:
                            logger.warning(f"[ELLE ALIM DANIŞMANI] {raw_sym}: {_adv_e}")

            # HAYALET TR SAHİPLENME TEMİZLİĞİ (27 Eki): borsadan senkronla sahiplenilen (BINANCE_TR_SYNC) gerçek TR kaydının miktarı borsada YOK
            # (bayat bakiye anlık görüntüsüyle yeniden sahiplenme, ya da satıştan kalan toz) -> kayıt silinir, SATIŞ EMRİ GÖNDERİLMEZ.
            # Güvenlik: yalnız hesap yanıtı gerçekten dolu geldiyse (API hatasında bakiyeler boş döner -> 'sıfır' sanılmasın) ve borsadaki miktar
            # yerel miktarın %5'inin altındaysa; kayıt en az 120 sn eski olmalı. Botun kendi girişi (tr_live) ve kâğıt kayıtlar kapsam dışı.
            try:
                _ph = [p for p in self.positions.values()
                       if p.market == "CRYPTO" and p.status == "OPEN" and getattr(p, "source", "") == "BINANCE_TR_SYNC"
                       and not getattr(p, "is_paper", False) and not getattr(p, "tr_live", False)]
                if _ph and binance_pos is not None:
                    _bb2 = get_broker("BINANCE")
                    _c2 = getattr(_bb2, "client", None)
                    _acc2 = _c2.get_account() if _c2 is not None and hasattr(_c2, "get_account") else {}
                    _bals = {str(b.get("asset", "")).upper(): float(b.get("free", 0) or 0) + float(b.get("locked", 0) or 0)
                             for b in (_acc2.get("balances") or [])}
                    if True:
                        for _p in _ph:
                            _have = _bals.get(_base_of(_p.symbol).upper(), 0.0)
                            try:
                                _age = (datetime.now(timezone.utc) - datetime.fromisoformat(str(_p.opened_at).replace("Z", "+00:00"))).total_seconds()
                            except Exception:
                                _age = 0.0
                            if is_phantom_tr_record(float(_p.quantity or 0), _have, _age, bool(_bals)):
                                logger.warning(f"👻 [HAYALET TR KAYDI] {_p.symbol}: yerel {_p.quantity} adet, borsada {_have} -> kayıt silindi (satış emri GÖNDERİLMEDİ).")
                                self.positions.pop(_p.id, None)
            except Exception as _gh:
                logger.warning(f"[HAYALET TR TEMİZLİĞİ] atlandı: {_gh}")

            # Alpaca Market Kapalıyken Bekleyen Emirler Koruması
            pending_broker_symbols = set()
            is_paper_trade = True
            try:
                from services.broker.factory import get_broker
                from core.config import settings
                # (Eskiden var olmayan `IS_PAPER_TRADE` ayarı okunuyordu -> LIVE modda bile hep PAPER broker sorgulanıyordu)
                alp_broker = get_broker("ALPACA")
                if alp_broker and hasattr(alp_broker, "get_pending_orders"):
                    pending_broker_symbols.update(alp_broker.get_pending_orders())
                    
                bin_broker = get_broker("BINANCE")
                if bin_broker and hasattr(bin_broker, "get_pending_orders"):
                    pending_broker_symbols.update(bin_broker.get_pending_orders())
            except Exception as e:
                logger.error(f"[PENDING ORDERS SYNC ERROR] {e}")

            try:
                self._sync_user_managed()
            except Exception as _ue:
                logger.error(f"[KULLANICI EMRİ] izleme hatası: {_ue}")

            # Hayalet Pozisyon Temizligi (Ghost Position Cleanup)
            # KULLANICI KORUMASI: Sistem Paper/Sanal modda çalışıyorsa (Binance veya Alpaca),
            # gerçek API'de (broker) pozisyon aranmaz! Senkronizasyon (Ghost Cleanup) iptal edilir.
            # Aksi takdirde manuel açılan (veya otonom girilen) karlı pozisyonlar 60. saniyede sıfırlanıp çöpe atılır.
            # Eskiden `is_paper_trade` sabit True idi (var olmayan IS_PAPER_TRADE ayarı) -> LIVE modda broker'da
            # TP/SL ile kapanmış hisse pozisyonları yerelde sonsuza dek "OPEN" kalıyordu. Artık yalnızca
            # LIVE modda, yalnızca Alpaca okuması BAŞARILIYSA ve yalnızca NASDAQ pozisyonları için çalışır
            # (kripto sembol biçimleri BTC_TRY/BTCUSDT farklı olduğundan yanlış silme riski var -> dokunulmaz).
            from core.config import settings as _cfg
            is_paper_trade = _cfg.alpaca_paper or (alpaca_pos is None)
            if not is_paper_trade:
                stale_positions = []
                now_utc = datetime.now(timezone.utc)
                for p in list(self.positions.values()):
                    if p.market == "NASDAQ" and p.status in ["OPEN", "PENDING_BROKER"] and p.symbol not in active_broker_symbols and p.symbol not in pending_broker_symbols:
                        try:
                            opened_time = datetime.fromisoformat(p.opened_at.replace("Z", "+00:00"))
                            if (now_utc - opened_time).total_seconds() > 60:
                                stale_positions.append(p)
                        except Exception:
                            stale_positions.append(p) # Eger tarih parse edilemezse silinebilir
                
                for sp in stale_positions:
                    _rsn, _px = self.resolve_offline_close(sp)
                    logger.info(f"[GHOST CLEANUP] {sp.symbol} broker'da yok (status={sp.status}) -> {_rsn}"
                                + (f" @ {_px} (gerçek dolum)" if _px else " (dolum yok: hayalet)"))
                    self.close_position(sp.id, _rsn, exit_price=_px)
                    self.positions.pop(sp.id, None)

            
            # Save the synced state to local db
            self.save_state()
        except Exception as e:
            logger.error(f"Failed to sync with broker: {e}")

    def load_state(self):
        self._state_load_failed = False
        try:
            # Okuma HATASI ile "kayıt yok" ayrılır: hata varsa boş durumla başlayıp sonraki save_state'in
            # gerçek pozisyon kayıtlarının üzerine yazması engellenir.
            try:
                data = db_manager.get_store_strict("wallet_state")
            except Exception as read_err:
                self._state_load_failed = True
                logger.error(f"🚨 [STATE LOAD] wallet_state okunamadı ({read_err}); kayıt KORUNUYOR, yazma durduruldu.")
                data = {}
            if data:
                self.initial_capital = data.get("initial_capital", float(settings.base_portfolio_size))
                self.realized_pnl = data.get("realized_pnl", 0.0)
                self.realized_pnl_try = data.get("realized_pnl_try", 0.0)
                self.total_commissions_paid = data.get("total_commissions_paid", 0.0)
                self.daily_stats = data.get("daily_stats", {})
                
                pos_data = data.get("positions", {})
                for pid, pdict in pos_data.items():
                    try:
                        self.positions[pid] = ActivePosition(**pdict)
                    except Exception as pe:     # tek bozuk kayıt diğerlerini yüklemeyi kesmesin
                        logger.error(f"[STATE LOAD] {pid} pozisyon kaydı yüklenemedi, atlandı: {pe}")
            
            # Trade history is managed in DB separately but cached for API usage (last 100)
            self.trade_history = db_manager.get_all_trade_history()
            try:   # DB'de kaynak/pazar sütunu yok: kaynak defterinden geri doldur (Kelly manuel alımları ayırabilsin)
                from services.engine.source_ledger import enrich_history as _eh
                _eh(self.trade_history)
            except Exception:
                pass

            # Otonom al-sat anahtari da kalicidir; sunucu yeniden baslasa bile korunur.
            auto_trade_data = db_manager.get_store("auto_trade_flag")
            if auto_trade_data:
                self.auto_trade_enabled = bool(auto_trade_data.get("auto_trade_enabled", False))

            # Gölge Arena Aktif Pozisyonlarını diskten yükle (Restart Koruma Güvencesi)
            try:
                from services.engine.shadow_archive_engine import shadow_archive_engine
                persisted_shadows = shadow_archive_engine.load_persisted_active_positions()
                if persisted_shadows and isinstance(persisted_shadows, dict):
                    for spid, spdict in persisted_shadows.items():
                        if isinstance(spdict, dict) and "CLOSED" not in spdict.get("status", ""):
                            self.shadow_positions[spid] = ActivePosition(**spdict)
            except Exception as se:
                logger.error(f"[SHADOW LOAD] Gölge pozisyonları geri yükleme hatası: {se}")
        except Exception as e:
            logger.error(f"State load error: {e}")

    def save_auto_trade_flag(self):
        try:
            db_manager.set_store("auto_trade_flag", {"auto_trade_enabled": self.auto_trade_enabled})
        except Exception as e:
            logger.error(f"Auto-trade flag save error: {e}")

    def save_state(self):
        from services.engine.ha_manager import ha_manager
        if not ha_manager.is_leader:
            return
        if getattr(self, "_state_load_failed", False):
            try:
                db_manager.get_store_strict("wallet_state")      # DB düzeldi mi?
                self._state_load_failed = False
                self.load_state() if not self.positions else None
            except Exception:
                logger.warning("[STATE SAVE] DB hâlâ okunamıyor; mevcut kaydın ezilmemesi için kayıt atlandı.")
                return
            
        try:
            # KOMISYON GUVENCESI: Kaydetmeden once CLOSED_OFFLINE_SYNC ve simülasyon
            # kaynaklı komisyonlari otomatik temizle — gercek olmayan islem komisyon sayilmaz.
            COMMISSION_EXEMPT = {
                "CLOSED_OFFLINE_SYNC", "SHADOW_CLOSED", "SIMULATION_CLOSE",
                "SYNC_CLOSE", "OFFLINE_SYNC", "MANUAL_SYNC"
            }
            clean_comm = round(sum(
                float(t.get("alpaca_commission", 0.0) or 0.0)
                for t in self.trade_history
                if t.get("reason", "") not in COMMISSION_EXEMPT
            ), 2)
            # Sadece hesaplanan deger gerçekten farkliysa guncelle (gereksiz yazma engeli)
            if abs(clean_comm - self.total_commissions_paid) > 0.01:
                self.total_commissions_paid = clean_comm

            db_manager.set_store("wallet_state", {
                "initial_capital": self.initial_capital,
                "realized_pnl": self.realized_pnl,
                "realized_pnl_try": self.realized_pnl_try,
                "total_commissions_paid": self.total_commissions_paid,
                "daily_stats": self.daily_stats,
                "positions": {pid: p.model_dump() for pid, p in self.positions.items()}
            })
        except Exception as e:
            logger.error(f"State save error: {e}")

    def reset_account(self):
        """Hesap Bakiyesini Alpaca'dan Çekerek Sıfırlama Metodu"""
        try:
            if settings.trading_mode in ["LIVE", "PAPER"]:
                from services.broker.factory import get_broker
                broker = get_broker(settings.active_broker)
                if broker and broker.api:
                    alpaca_equity = broker.get_account_balance()
                    if alpaca_equity > 0:
                        self.initial_capital = float(alpaca_equity)
                    else:
                        self.initial_capital = float(settings.base_portfolio_size)
                else:
                    self.initial_capital = float(settings.base_portfolio_size)
            else:
                self.initial_capital = float(settings.base_portfolio_size)
        except Exception as e:
            logger.error(f"Alpaca bakiye çekme hatası (Sıfırlama): {e}")
            self.initial_capital = float(settings.base_portfolio_size)
            
        self.realized_pnl = 0.0
        self.total_commissions_paid = 0.0
        self.positions.clear()
        self.trade_history.clear()
        db_manager.delete_all()
        self.save_state()

    @property
    def allocated_margin(self) -> float:
        """Açık pozisyonlardaki teminat toplamı"""
        return round(sum(p.nominal_value for p in self.positions.values() if p.status == "OPEN"), 2)

    @property
    def total_unrealized_pnl(self) -> float:
        """Açık pozisyonların anlık net PnL toplamı"""
        return round(sum(p.unrealized_pnl for p in self.positions.values() if p.status == "OPEN"), 2)

    @property
    def available_cash(self) -> float:
        """Kasadaki kullanılabilir serbest nakit tutarı (Alpaca'dan canlı çekilir)"""
        from core.config import settings
        if settings.trading_mode in ["PAPER", "LIVE"]:
            try:
                from services.broker.factory import get_broker
                broker = get_broker(settings.active_broker)
                if broker:
                    return round(broker.get_cash_balance(), 2)
            except Exception as e:
                logger.error(f"[CASH FETCH ERROR] {e}")
                
        # Fallback to local calculation
        return round(max(0.0, self.initial_capital + self.realized_pnl - self.allocated_margin), 2)

    @property
    def total_account_equity(self) -> float:
        """NET KASA PORTFÖY DEĞERİ
        DÜZELTME: Bu property Alpaca balance çekmeye çalışıyor, hata alınca 0 dönüyor.
        Bu durum kripto işlemlerini INSUFFICIENT_GLOBAL_BUDGET ile engelliyor.
        Güvenli fallback: Alpaca hatası veya bağlantı kopukluğu durumunda
        crypto_paper_budget'i baz alarak çalışmaya devam et.
        """
        from core.config import settings
        try:
            from services.broker.factory import get_broker
            broker = get_broker(settings.active_broker)
            if broker:
                balance = broker.get_account_balance()
                if balance and balance > 10.0:  # Sıfır/geçersiz değerleri reddet
                    return round(balance, 2)
        except Exception as e:
            logger.warning(f"[EQUITY FETCH] Broker bakiye alınamadı ({e}), local fallback kullanılıyor.")

        # Güvenli Fallback: Broker bağlantısı kopuk olsa bile işlem yapabilmek için
        # Crypto bütçesi + realized PnL + unrealized PnL kullan
        local_equity = self.initial_capital + self.realized_pnl + self.total_unrealized_pnl
        if local_equity > 10.0:
            return round(local_equity, 2)
        # Son çare: config'den crypto_paper_budget'i kullan (Alpaca tamamen çevrimdışı durumu)
        return float(getattr(settings, 'crypto_paper_budget', 1600.0))

    @property
    def account_balance(self) -> float:
        """Geriye dönük uyumluluk için Net Kasa Değeri"""
        return self.total_account_equity

    def calculate_alpaca_commission(self, symbol: str, market: str, entry_price: float, exit_price: float, quantity: float, nominal_value: float) -> Dict[str, float]:
        """
        Alpaca Markets Doğrusal Komisyon ve Yasal Ücret (SEC + FINRA TAF + Slippage) Modeli
        """
        notional_entry = nominal_value
        notional_exit = quantity * exit_price
        
        if market == "CRYPTO":
            buy_comm = round(notional_entry * 0.0015, 4)
            sell_comm = round(notional_exit * 0.0015, 4)
            sec_fee = 0.0
            finra_fee = 0.0
        else:
            buy_comm = 0.0
            sell_comm = 0.0
            sec_fee = round(notional_exit * 0.0000278, 4)
            finra_fee = round(min(8.30, max(0.01, quantity * 0.000166)), 4)

        slippage_cost = round((notional_entry + notional_exit) * 0.0008, 4)
        # Kullanıcı talebi: Sadece Alpaca'nın kestiği GERÇEK borsa komisyonları sayılacak, 
        # botun kendi hesapladığı otonom/sanal "kayma (slippage)" zararı komisyona dahil edilmeyecek.
        total_comm = round(buy_comm + sell_comm + sec_fee + finra_fee, 2)
        
        return {
            "buy_comm": buy_comm,
            "sell_comm": sell_comm,
            "sec_fee": sec_fee,
            "finra_fee": finra_fee,
            "slippage_cost": slippage_cost,
            "total_commission": total_comm
        }

    def get_dynamic_position_capital(self, symbol: str, confidence_score: float = 0.5) -> float:
        """
        Kasa Bakiyesine Göre Dinamik Pozisyon Bütçesi + Süpervizör Risk Çarpanı + Kelly Kriteri
        """
        from core.config import settings
        
        sym_upper = symbol.upper()
        from core.markets import classify_market as _cm0
        is_crypto = _cm0(sym_upper) == "CRYPTO"
        
        if is_crypto:
            # Kullanıcı talebi: Kripto aktif bütçe dinamik, Maksimum 6 pozisyon. 
            active_budget_limit = float(settings.crypto_paper_budget)
            max_pos = settings.max_positions_for("CRYPTO")
            
            allocated_crypto = sum(
                p.nominal_value for p in self.positions.values() 
                if p.status in ["OPEN", "PENDING_BROKER", "PENDING_CLOSE"] and p.market == "CRYPTO" and settings.in_ledger(p)
            )
            available = active_budget_limit - allocated_crypto
        else:
            # Alpaca (Hisse Senedi) Kesin Bütçesi: 8 Bin Dolar (12 Pozisyon)
            active_budget_limit = float(settings.stock_budget_usd)
            max_pos = settings.max_positions_for("NASDAQ")
            
            allocated_stock = sum(
                p.nominal_value for p in self.positions.values()
                if p.status in ["OPEN", "PENDING_BROKER", "PENDING_CLOSE"] and p.market != "CRYPTO"
            )
            available = active_budget_limit - allocated_stock
        
        # KULLANICI KURALI: Oransal pay bölüştürmesi (Fractional Allocation)
        # Kriptoda 1/6 (%16.6), Hisselerde 1/12 (%8.3) baz pay.
        base_alloc_pct = 1.0 / max_pos if max_pos > 0 else 0.10
        
        # Güvene (Confidence) göre oransal payı esnetme (± %30 esneklik)
        # Yani %8.3 baz pay, %5.8 ile %10.8 arası dengeleme yapar.
        esneme_orani = base_alloc_pct * 0.30
        alloc_pct = base_alloc_pct + (confidence_score - 0.5) * (esneme_orani * 2)
        alloc_pct = max(base_alloc_pct - esneme_orani, min(base_alloc_pct + esneme_orani, alloc_pct))
        
        try:
            from services.engine.supervisor_agent import supervisor_agent
            multiplier = supervisor_agent.calculate_dynamic_budget_multiplier(self.market_prices)
        except ImportError:
            multiplier = 1.0
            
        base_capital = round(active_budget_limit * alloc_pct, 2)
        adjusted_capital = base_capital * multiplier
        
        # Limitler (Bir işleme kasa bütçesinin en fazla %25'i basılabilir)
        cap = max(10.0, min(adjusted_capital, active_budget_limit * 0.25)) 
        
        # Kalan serbest nakitten (available) fazla alınamaz
        return min(cap, max(10.0, available * 0.95))

    def _refresh_shadow_prices_rest(self, max_age_sec: float = 60.0, min_interval_sec: float = 30.0) -> int:
        """Canlı akışta (TradingView tarayıcı ~150 sembol) olmayan/bayat kripto USDT gölge pozisyonlarının fiyatını Binance REST'ten tazeler.

        Darwin arena akışta bulunmayan çiftleri (KORUBUSDT, NVDABUSDT...) seçebiliyordu: fiyat hiç gelmediği için pozisyon 24 saat
        donuk kalıyor, TP/SL ölçülemiyor, öğrenme verisi boşa gidiyordu. Tek toplu çağrı, en fazla 30 sn'de bir; hata sessizce atlanır.
        """
        now = time.time()
        if now - getattr(self, "_shadow_rest_ts", 0.0) < min_interval_sec:
            return 0
        need = []
        for pos in self.shadow_positions.values():
            if "CLOSED" in pos.status or pos.market != "CRYPTO":
                continue
            sym = pos.symbol.upper().replace("BINANCE:", "").replace("CRYPTO:", "")
            if not sym.endswith("USDT"):
                continue
            rec = self.market_prices.get(pos.symbol) or {}
            ts = rec.get("last_updated_ts")
            if float(rec.get("price") or 0.0) <= 0 or ts is None or (now - float(ts)) > max_age_sec:
                need.append((pos.symbol, sym))
        if not need:
            return 0
        self._shadow_rest_ts = now
        try:
            import requests
            r = requests.get("https://api.binance.com/api/v3/ticker/price", timeout=4)
            if r.status_code != 200:
                return 0
            book = {d["symbol"]: float(d["price"]) for d in r.json() if d.get("symbol") and d.get("price")}
        except Exception as e:
            logger.debug(f"[SHADOW REST] fiyat tazeleme atlandı: {e}")
            return 0
        updated = 0
        for key, sym in need:
            p_val = book.get(sym, 0.0)
            if p_val <= 0:
                continue
            rec = dict(self.market_prices.get(key) or {})
            rec.update({
                "price": p_val,
                "high": max(float(rec.get("high") or 0.0), p_val),
                "low": min(float(rec.get("low") or p_val), p_val),
                "market": rec.get("market") or "CRYPTO",
                "last_updated_ts": now,
                "source": "BINANCE_REST_SHADOW",
            })
            rec.setdefault("change_pct", 0.0)
            self.market_prices[key] = rec
            updated += 1
        return updated

    def get_live_prices(self, fetch_new: bool = True) -> Dict[str, Any]:
        """
        TradingView resmi scanner sunucularından anlık gerçek piyasa fiyatlarını çeker.
        """
        if fetch_new:
            tv_live = tradingview_live_client.fetch_live_market_data()
            for sym, tv_data in tv_live.items():
                if sym not in self.market_prices:
                    self.market_prices[sym] = {
                        "price": tv_data.get("price", 0.0),
                        "change_pct": tv_data.get("change_pct", 0.0),
                        "high": tv_data.get("high", 0.0),
                        "low": tv_data.get("low", 0.0),
                        "market": tv_data.get("market", "UNKNOWN"),
                        "last_updated_ts": tv_data.get("last_updated_ts", time.time()),
                        "source": tv_data.get("source", "UNKNOWN")
                    }
                else:
                    self.market_prices[sym]["price"] = tv_data.get("price", self.market_prices[sym].get("price", 0.0))
                    self.market_prices[sym]["change_pct"] = tv_data.get("change_pct", self.market_prices[sym].get("change_pct", 0.0))
                    self.market_prices[sym]["high"] = tv_data.get("high", self.market_prices[sym].get("high", self.market_prices[sym].get("price", 0.0)))
                    self.market_prices[sym]["low"] = tv_data.get("low", self.market_prices[sym].get("low", self.market_prices[sym].get("price", 0.0)))
                    self.market_prices[sym]["market"] = tv_data.get("market", self.market_prices[sym].get("market", "UNKNOWN"))
                    self.market_prices[sym]["last_updated_ts"] = tv_data.get("last_updated_ts", time.time())
                    self.market_prices[sym]["source"] = tv_data.get("source", self.market_prices[sym].get("source", "UNKNOWN"))
                # Zenginleştirme alanları (RSI/CMF/hacim/ATR/MTF): eskiden kopyalanmıyordu -> arena tick'inde hep boştu (RSI 50, hacim 1.0 varsayımı,
                # 1s/4s ivme görünmezdi). Değer yoksa (None) olduğu gibi taşınır: tüketiciler uydurma varsayılana düşmez, eksik olarak işaretler.
                for _k in ("rsi", "cmf", "volume_ratio", "atr_pct", "mtf"):
                    if _k in tv_data:
                        self.market_prices[sym][_k] = tv_data[_k]

            # Makro Foresight Kontrolü - Ağır İşlem, sadece yeni veri geldiğinde hesapla
            macro_eval = advanced_analytics_engine.check_macro_correction_risk(self.market_prices)
            self.is_macro_standby = macro_eval.get("is_standby_required", False)
            self.macro_standby_reason = macro_eval.get("message", "")
            try:                                            # Makro radar L2+: yeni GERÇEK girişler durur (haber/sürpriz/öncü gösterge)
                from services.engine.macro_event_radar import macro_event_radar
                _d = macro_event_radar.get_defense()
                if _d["block_new_entries"]:
                    self.is_macro_standby = True
                    self.macro_standby_reason = f"MAKRO RADAR L{_d['level']}: {'; '.join(_d['reasons'][:2])}"
            except Exception as _re:
                logger.debug(f"[MACRO RADAR] standby kontrolü atlandı: {_re}")

        # 1. SHADOW POSITIONS EVALUATION (O(K) Hızlı Tek Geçiş - Sıfır Darboğaz)
        if fetch_new and self.shadow_positions:
            self._refresh_shadow_prices_rest()
            closed_any = False
            for pid, pos in list(self.shadow_positions.items()):
                if "CLOSED" in pos.status:
                    continue
                duration = _shadow_age_min(pos)
                m_data = self.market_prices.get(pos.symbol)
                curr = float(m_data.get("price", pos.current_price) or pos.current_price) if m_data else 0.0
                if curr <= 0:
                    # Fiyatı gelmeyen (kapalı seans / akıştan düşmüş) gölge pozisyon sonsuza dek açık kalmasın (zombi):
                    # 24 saat dolunca son bilinen fiyattan arşive alınır.
                    if duration < SHADOW_MAX_HOLD_MIN or float(pos.current_price or 0.0) <= 0:
                        continue
                    curr, m_data = float(pos.current_price), {}
                pos.current_price = curr
                pnl_pct = round(((curr - pos.entry_price) / pos.entry_price) * 100.0, 2)
                pos.unrealized_pnl = round((curr - pos.entry_price) * pos.quantity, 2)
                pos.unrealized_pnl_pct = pnl_pct
                

                is_closed = False
                is_success = False
                exit_reason = "UNKNOWN"

                # 🛡️ SAAT 02:00 - 05:00 ASYA FIRTINASI BAŞA-BAŞ ZIRHI (Midnight Free-Roll Armor)
                # Saat 02:00'ye gelindiğinde açık kalan kripto pozisyonu kârdaysa anında Başa-Başa kilitlenir!
                from datetime import timedelta as _td
                now_trt_dt = datetime.now(timezone.utc) + _td(hours=3)
                if (2 <= now_trt_dt.hour < 5) and pos.market == "CRYPTO" and pnl_pct >= 0.2:
                    be_price = round(pos.entry_price * 1.002, 8) if pos.side == "BUY" else round(pos.entry_price * 0.998, 8)
                    if (pos.side == "BUY" and be_price > pos.stop_loss_price) or (pos.side == "SELL" and be_price < pos.stop_loss_price):
                        pos.stop_loss_price = be_price
                        pos.break_even_activated = True
                        logger.info(f"🌙 [ASYA ZIRHI] {pos.symbol} TSİ {now_trt_dt.strftime('%H:%M')} Asya seansı başladı. Kârdaki pozisyon Başa-Başa (${be_price}) kilitlendi, fırtına riski sıfırlandı!")

                # 🛡️ DİNAMİK İZ SÜRÜCÜ KÂR KORUMA MODU (Trailing Stop & Free-Roll Zırhı)
                if pos.side == "BUY":
                    if curr > getattr(pos, "highest_price_seen", 0.0):
                        pos.highest_price_seen = curr
                    
                    # 1. Kademeli Başa-Baş Koruması: +%1.5 Kârda Stop seviyesini Giriş + %0.4'e taşı
                    if pnl_pct >= 1.50 and not getattr(pos, "break_even_activated", False):
                        be_price = round(pos.entry_price * 1.004, 8)
                        if be_price > pos.stop_loss_price:
                            pos.stop_loss_price = be_price
                            pos.break_even_activated = True
                            logger.info(f"🛡️ [GÖLGE BAŞABAŞ] {pos.symbol} +%{pnl_pct:.2f} kârda. Stop ${be_price:.4f} seviyesine kilitlendi.")

                    # 2. İz Sürücü Stop (Trailing): +%2.5 Kârda Zirveden %1.5 takip
                    if pnl_pct >= 2.50:
                        trail_sl = round(pos.highest_price_seen * 0.985, 8)
                        if trail_sl > pos.stop_loss_price:
                            pos.stop_loss_price = trail_sl
                            pos.trailing_stop_activated = True

                    # 3. Sıkı İz Sürücü (Tight Trailing): +%4.5+ Kârda Zirveden %1.2 takip
                    if pnl_pct >= 4.50:
                        tight_trail_sl = round(pos.highest_price_seen * 0.988, 8)
                        if tight_trail_sl > pos.stop_loss_price:
                            pos.stop_loss_price = tight_trail_sl

                if pos.side == "BUY":
                    if curr >= pos.target_profit_price:
                        if not getattr(pos, 'partial_profit_taken', False):
                            pos.partial_profit_taken = True
                            pos.stop_loss_price = round(pos.entry_price * 1.002, 8)
                            pos.target_profit_price = round(pos.entry_price * 1.50, 8)
                            logger.info(f"🚀 [SHADOW MOONBAG] {pos.symbol} %4+ hedefine ulaştı! %50 kâr kilitlendi, SL Giriş Fiyatına (Breakeven: ${pos.stop_loss_price}) çekildi, kalan %50 trende bırakıldı.")
                            continue
                        else:
                            is_closed = True
                            is_success = True
                            exit_reason = "TAKE_PROFIT_RUNNER"
                    elif curr <= pos.stop_loss_price:
                        try:
                            from services.risk_engine.dynamic_sl_tp import wick_shield
                            should_exit, reason, _ = wick_shield.evaluate_sl_breach(
                                pos.id, pos.symbol, curr, pos.stop_loss_price, is_crypto=(pos.market == "CRYPTO")
                            )
                            if should_exit:
                                is_closed = True
                                is_success = (curr >= pos.entry_price)
                                exit_reason = "STOP_LOSS_TRIGGERED"
                        except Exception:
                            is_closed = True
                            is_success = (curr >= pos.entry_price)
                            exit_reason = "STOP_LOSS_TRIGGERED"
                    else:
                        try:
                            from services.risk_engine.dynamic_sl_tp import wick_shield
                            wick_shield.reset_breach(pos.id, pos.symbol)
                        except Exception:
                            pass
                else: # SELL
                    if curr <= pos.target_profit_price:
                        is_closed = True
                        is_success = True
                        exit_reason = "TAKE_PROFIT_SELL"
                    elif curr >= pos.stop_loss_price:
                        try:
                            from services.risk_engine.dynamic_sl_tp import wick_shield
                            should_exit, reason, _ = wick_shield.evaluate_sl_breach(
                                pos.id, pos.symbol, curr, pos.stop_loss_price, is_crypto=(pos.market == "CRYPTO")
                            )
                            if should_exit:
                                is_closed = True
                                is_success = (curr <= pos.entry_price)
                                exit_reason = "STOP_LOSS_SELL"
                        except Exception:
                            is_closed = True
                            is_success = (curr <= pos.entry_price)
                            exit_reason = "STOP_LOSS_SELL"
                    else:
                        try:
                            from services.risk_engine.dynamic_sl_tp import wick_shield
                            wick_shield.reset_breach(pos.id, pos.symbol)
                        except Exception:
                            pass

                # 💨 HACİM ÇEKİLMESİ ERKEN TAHLİYE SENSÖRÜ (Volume Fade Eject)
                if not is_closed and duration >= 15 and pos.market == "CRYPTO":
                    vol_r = float(m_data.get("volume_ratio", 1.0) or 1.0)
                    cmf_v = float(m_data.get("cmf", 0.0) or 0.0)
                    if vol_r < 0.45 and cmf_v < -0.05 and pnl_pct < 0.2:
                        is_closed = True
                        is_success = (pnl_pct > 0)
                        exit_reason = "CLOSED_VOLUME_FADE"

                # ⚡ GECE LİKİDASYON ŞOKU KORUMASI (Yalnızca % -12.0 ve altı felaket çöküşlerinde)
                # Standart stop ve nefes payı kararları Konsey'in dinamik elastik SL'ine aittir.
                if not is_closed and pos.market == "CRYPTO" and pnl_pct <= -12.0:
                    is_closed = True
                    is_success = False
                    exit_reason = "CLOSED_FLASH_CRASH"

                # ⏳ EN FAZLA 24 SAAT (kullanıcı kararı 2026-10-16): gölge arena test alanıdır; varlık kendi TP/SL/iz sürücüsüyle
                # 24 saate kadar yaşar, sonra kapatılıp geçmişe alınır (eski 2 saatlik zorunlu rotasyon kısa vadeli veriyle sınırlıyordu).
                # Arena karnesi (darwin_arena_rotation) kendi 2 sa ölçüm penceresini ayrıca tutar; bu yalnız gölge pozisyonun ömrüdür.
                if not is_closed and duration >= SHADOW_MAX_HOLD_MIN:
                    is_closed = True
                    is_success = (pnl_pct > 0)
                    exit_reason = "CLOSED_24H_MAX"
                    # Kapanan sembol 40 dakika dinlenme karantinasına alınır (yeni ilk 4 elit adaya yer açılır)
                    if not hasattr(self, "shadow_cooldown"):
                        self.shadow_cooldown = {}
                    self.shadow_cooldown[pos.symbol.upper().replace("BINANCE:", "").replace("CRYPTO:", "")] = time.time() + 2400
                    
                if is_closed:
                    pos.status = "SHADOW_CLOSED"
                    try:
                        from services.engine.shadow_archive_engine import shadow_archive_engine
                        shadow_archive_engine.record_shadow_closed(
                            pos=pos, exit_price=curr, exit_reason=exit_reason,
                            is_success=is_success, duration_mins=duration
                        )
                    except Exception as se:
                        logger.error(f"[SHADOW ARCHIVE RECORD ERROR] {se}")

                    try:
                        from services.engine.trade_journal_learning import trade_journal_engine
                        trade_journal_engine.evaluate_shadow_trade_autopsy(
                            symbol=pos.symbol, side=pos.side, entry_price=pos.entry_price,
                            exit_price=curr, pnl_pct=pnl_pct, duration_mins=duration, success=is_success
                        )
                    except Exception as e:
                        logger.error(f"[SHADOW EVAL ERROR] {e}")

                    # Akış-dışı çift karnesi (YALNIZ ÖLÇÜM, ana sisteme yazmaz): fiyatı TradingView tarayıcısından gelmeyen çiftler ayrı izlenir.
                    try:
                        from services.engine.offfeed_scorecard import offfeed_scorecard
                        _src = (self.market_prices.get(pos.symbol) or {}).get("source", "")
                        _mfe = ((float(getattr(pos, "highest_price_seen", 0.0) or 0.0) - pos.entry_price) / pos.entry_price * 100.0) if pos.entry_price else None
                        offfeed_scorecard.record(
                            symbol=pos.symbol, off_feed=(_src != "TRADINGVIEW_LIVE_SCANNER"), pnl_pct=pnl_pct,
                            pnl_usd=float(pos.unrealized_pnl or 0.0), duration_min=duration, exit_reason=exit_reason,
                            market=pos.market, mfe_pct=_mfe, closed_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                            pos_id=pid,
                        )
                    except Exception as _oe:
                        logger.debug(f"[OFFFEED KARNE] kayıt atlandı: {_oe}")

                    del self.shadow_positions[pid]
                    closed_any = True

            if closed_any:
                try:
                    from services.engine.shadow_archive_engine import shadow_archive_engine
                    shadow_archive_engine.save_active_positions(self.shadow_positions)
                except Exception:
                    pass

        # 2. DICT TRANSFORMATION
        updated_data = {}
        for sym, data in self.market_prices.items():
            if not isinstance(data, dict):
                continue
            is_open, _, _ = market_hours_validator.is_market_open(sym)
            has_active_pos = any(p.status == "OPEN" and p.symbol.upper() == sym for p in self.positions.values())
            
            price = float(data.get("price", 0.0) or 0.0)
            change_pct = float(data.get("change_pct", 0.0) or 0.0)
            high = float(data.get("high", price) or price)
            low = float(data.get("low", price) or price)
            market_type = data.get("market", "CRYPTO" if ("USDT" in sym or "TRY" in sym) else "STOCK")

            updated_data[sym] = {
                "symbol": sym,
                "price": price,
                "change_pct": change_pct,
                "high": high,
                "low": low,
                "market": market_type,
                "is_open": is_open,
                "has_active_position": has_active_pos,
                "source": data.get("source", "TRADINGVIEW_REALTIME_FEED"),
                "last_update": datetime.now(TRT).strftime("%H:%M:%S"),
                "last_updated_ts": data.get("last_updated_ts"),
                # Sıralama/arena için zenginleştirilmiş alanlar (yoksa None; tüketiciler varsayılana düşer)
                **{k: data[k] for k in ("volume_ratio", "xray_ratio", "cmf", "rsi_mtf", "rsi", "atr", "atr_pct",
                                        "hedef_price", "hedef_pct", "confidence", "badge", "mtf") if k in data},
                "data_age_seconds": round(max(0.0, time.time() - data["last_updated_ts"]), 1) if data.get("last_updated_ts") else None
            }

        if fetch_new:
            # Açık pozisyonların PnL ve Başa Baş (Break-Even) kontrolü
            self._evaluate_open_positions()
            
            # Otonom (Auto-Trade) Alım Denetleyicisi
            if self.auto_trade_enabled:
                self._autonomous_opportunity_hunter()

            # 🏛️ DARWIN GLADYATÖR ARENASI: Saat Başı Top-4 Snapshot & Geçmiş Denetim
            try:
                from services.engine.darwin_tournament_engine import darwin_tournament_engine
                darwin_tournament_engine.take_hourly_snapshot(updated_data)
                darwin_tournament_engine.evaluate_pending_rounds(updated_data)
            except Exception as e:
                logger.warning(f"[DARWIN ARENA] saatlik snapshot/denetim hatası: {e}")

        self.market_ticks = updated_data

        return {
            "timestamp": datetime.now(TRT).strftime("%Y-%m-%d %H:%M:%S UTC+3"),
            "account_balance": self.total_account_equity,
            "cash_balance": self.available_cash,
            "allocated_margin": self.allocated_margin,
            "realized_pnl": self.realized_pnl,
            "open_positions_count": len([p for p in self.positions.values() if p.status == "OPEN"]),
            "market_ticks": updated_data,
            "is_macro_standby": self.is_macro_standby,
            "macro_standby_reason": self.macro_standby_reason
        }

    
    def open_shadow_position(self, symbol: str, side: str = "BUY", tp_pct: float = 3.0, sl_pct: float = 1.5, entry_price_override: float = 0.0, reason: str = "", market: Optional[str] = None, bypass_quota: bool = False):
        if not market:
            market = market_hours_validator.get_market_type(symbol)
        
        # OTONOM ÖĞRENİM KORUMASI: Piyasa kapalıyken sahte işlem (shadow trade) açmayı reddet.
        # Böylece ML motoruna, piyasa kapalıyken yaşanan yatay ve anlamsız hareketler çöp veri olarak kaydedilmez.
        is_open, _, _info = market_hours_validator.is_market_open(symbol)
        if not is_open:
            logger.info(f"🛑 [SHADOW REJECTED] {symbol} piyasası kapalı. Çöp otonom veri birikimini önlemek için işlem reddedildi.")
            return None
        # NASDAQ ön/sonra seansı: Alpaca genişletilmiş saat ayarı seansı 'açık' sayar ama tick fiyatı donuk gelir (panelde 0.00% PnL satırları,
        # 52 NO_MOVEMENT). Gölge test yalnız normal seansta; gerçek emir yolu (is_market_open) bu kuraldan etkilenmez.
        if str(market).upper() in ("NASDAQ", "US_STOCK", "STOCK") and str((_info or {}).get("session", "REGULAR")) != "REGULAR":
            logger.info(f"🛑 [SHADOW REJECTED] {symbol} ABD ön/sonra seansında (fiyat donuk): gölge test yalnız normal seansta açılır.")
            return None

        # Fiyat kontrolü ve güvenli tamamlama
        if entry_price_override <= 0.0:
            tick = self.market_ticks.get(symbol, {})
            entry_price_override = float(tick.get("price") or tick.get("current_price") or 0.0)
            if entry_price_override <= 0.0:
                logger.warning(f"⚠️ [SHADOW ABORT] {symbol} için geçerli fiyat bulunamadı ({entry_price_override}).")
                return None

        # 🧬 DARWİNİZM DERSİ 1: 24 SAAT TOKSİK KARANTİNA KONTROLÜ (Gölge Arena Gerçek Protokol İkizidir!)
        try:
            from services.risk_engine.consecutive_loss_breaker import consecutive_loss_breaker
            is_paused, p_reason = consecutive_loss_breaker.is_trading_paused(symbol, ignore_global=True)
            if is_paused:
                logger.warning(f"🛡️ [SHADOW BLOCKED] {symbol} 24 saatlik karantinada! ({p_reason}). Gölge işlem açılmadı.")
                return None
        except Exception:
            pass

        # 🎯 DİJİTAL İKİZ KASA DİSİPLİNİ & DARWİN ARENA KÜMÜLATİF TEST ROTASYONU
        now_trt_h = (datetime.now(timezone.utc).hour + 3) % 24
        clean_upper = symbol.upper().replace("BINANCE:", "").replace("CRYPTO:", "")
        is_darwin = bypass_quota or ("DARWIN" in reason.upper())
        # Gece kilidi gerçek-para ikizi gölge girişlerinde sürer; Darwin ARENA seçimleri (test/öğrenme) ise gece de girer:
        # aksi halde Asya seansı verisi hiç toplanmaz ve kilidin kendisi ölçülemez (kullanıcı kararı 2026-10-16: arena özgür test alanı).
        if market == "CRYPTO" and (2 <= now_trt_h < 5) and clean_upper not in ("BTCUSDT", "ETHUSDT", "BTC", "ETH") and not is_darwin:
            logger.warning(f"🌙 [NOCTURNAL LOCK] {symbol} TSİ 02:00-05:00 Gece Kilidi devrede. Altcoin gölge işlem açılmadı.")
            return None

        if not is_darwin:
            crypto_open = sum(1 for p in self.shadow_positions.values() if p.market == "CRYPTO" and "SHADOW_OPEN" in p.status)
            nasdaq_open = sum(1 for p in self.shadow_positions.values() if p.market in ("NASDAQ", "US_STOCK", "STOCK") and "SHADOW_OPEN" in p.status)
            bist_open = sum(1 for p in self.shadow_positions.values() if p.market == "BIST" and "SHADOW_OPEN" in p.status)
            total_shadow_open = crypto_open + nasdaq_open + bist_open

            # Gölge otonom arena TEST modudur: sınırlar ayarlardan (shadow_*; varsayılan toplam 40) — örnek zenginliği = öğrenme verisi.
            _sh_total, _sh_c, _sh_n, _sh_b = (int(settings.shadow_total_max), int(settings.shadow_quota_crypto),
                                              int(settings.shadow_quota_nasdaq), int(settings.shadow_quota_bist))
            if total_shadow_open >= _sh_total:
                logger.info(f"🚧 [SHADOW TOPLAM KOTA DOLU] Toplam {_sh_total} gölge varlık kotası doldu ({total_shadow_open}/{_sh_total}).")
                return None

            if market == "CRYPTO" and crypto_open >= _sh_c:
                logger.info(f"🚧 [SHADOW KOTA DOLU] Kripto kotası dolu ({crypto_open}/{_sh_c}).")
                return None
            elif market in ("NASDAQ", "US_STOCK", "STOCK") and nasdaq_open >= _sh_n:
                logger.info(f"🚧 [SHADOW KOTA DOLU] NASDAQ kotası dolu ({nasdaq_open}/{_sh_n}).")
                return None
            elif market == "BIST" and bist_open >= _sh_b:
                logger.info(f"🚧 [SHADOW KOTA DOLU] BIST kotası dolu ({bist_open}/{_sh_b}).")
                return None

        # Zaten açık olan bir gölge pozisyon varsa tekrar açma (Mükerrerlik engeli - Aynıları hariç kuralı)
        clean_target = symbol.upper().replace("BINANCE:", "").replace("CRYPTO:", "")
        for existing_p in self.shadow_positions.values():
            clean_exist = existing_p.symbol.upper().replace("BINANCE:", "").replace("CRYPTO:", "")
            if clean_exist == clean_target and "SHADOW_OPEN" in existing_p.status:
                logger.info(f"ℹ️ [SHADOW SKIPPED] {symbol} zaten gölge arenada açık (Aynıları hariç kuralı).")
                return None
            
        pos_id = f"SHADOW-{symbol}-{int(time.time())}"
        target_profit_price = round(entry_price_override * (1 + (tp_pct / 100)), 8)
        stop_loss_price = round(entry_price_override * (1 - (sl_pct / 100)), 8)

        # Gerçek kasa simülasyonu: 100$ tahsisat ve net lot miktarı
        simulated_capital = 100.0
        qty = round(simulated_capital / entry_price_override, 6) if entry_price_override > 0 else 1.0
        nominal_val = round(qty * entry_price_override, 2) if entry_price_override > 0 else simulated_capital

        pos = ActivePosition(
            id=pos_id,
            symbol=symbol,
            market=market,
            side=side,
            entry_price=entry_price_override,
            current_price=entry_price_override,
            quantity=qty,
            nominal_value=nominal_val,
            target_profit_price=target_profit_price,
            stop_loss_price=stop_loss_price,
            break_even_trigger_price=round(entry_price_override * 1.025, 8),
            opened_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            status=f"SHADOW_OPEN ({reason})",
            is_paper=True
        )
        self.shadow_positions[pos_id] = pos
        # Oynaklık ölçümü (YALNIZ ÖLÇÜM, girişi engellemez): açılıştaki atr_pct kaydedilir, kapanışta piyasa x oynaklık bandı karnesine işlenir.
        try:
            from services.engine.offfeed_scorecard import offfeed_scorecard
            _atr = (self.market_prices.get(symbol) or {}).get("atr_pct")
            offfeed_scorecard.note_open(pos_id, float(_atr) if _atr not in (None, "") else None)
        except Exception as _ve:
            logger.debug(f"[OFFFEED KARNE] oynaklık notu atlandı: {_ve}")
        try:
            from services.engine.shadow_archive_engine import shadow_archive_engine
            shadow_archive_engine.save_active_positions(self.shadow_positions)
        except Exception:
            pass
        logger.info(f"🧬 [SHADOW DIGITAL TWIN] {symbol} elit sinyal gerçek kasa disipliniyle (100$ tahsis) gölgede açıldı. Neden: {reason}")
        return pos

    def open_position(self, symbol: str, capital: Optional[float] = None, side: str = "BUY", tp_pct: float = 3.0, sl_pct: float = 1.5, entry_price_override: Optional[float] = None, atr_value: float = 0.0, use_chandelier_exit: bool = True, qty_override: Optional[float] = None, status: str = "OPEN", confidence_score: Optional[float] = None, entry_indicators: Optional[Dict[str, Any]] = None, is_manual: bool = False, live_tr: bool = False) -> Optional[ActivePosition]:
        # MAKRO FORESIGHT KORUMASI: Serbest bakiyeyi güvende tut.
        if self.is_macro_standby and not is_manual:
            logger.warning(f"MAKRO KORUMA AKTİF: İşlem reddedildi ({symbol}). {self.macro_standby_reason}")
            return None

        sym = symbol.upper()
        # NORMALIZE SYMBOL: Prevent BATUSD vs BATUSDT duplicates
        if sym.endswith("USD") and sym != "USD":
            sym = sym + "T"
            
        if entry_price_override and entry_price_override > 0:
            curr_price = entry_price_override
        else:
            curr_price = self.market_prices.get(sym, {}).get("price", 100.0)
            
        # Piyasa kimliği TEK kaynaktan (BTCTRY / çıplak BTC kripto; GBTC hisse). Eskiden TRY çiftleri NASDAQ kaydolup
        # kripto kotası/bütçesini atlıyor ve Alpaca'ya emir gidiyordu.
        from core.markets import classify_market as _cm
        market = _cm(sym)

        if capital is None or capital <= 0 or capital > self.available_cash:
            capital = self.get_dynamic_position_capital(sym)

        # OTONOM KORUMA (ML Stop-Hunt Evader)
        try:
            from services.risk_engine.stop_hunt_evader import stop_hunt_evader
            capital, sl_pct = stop_hunt_evader.get_evasion_parameters(sym, capital, sl_pct)
        except Exception as e:
            logger.warning(f"[EVADER ERROR] {e}")

        open_count_all = len([p for p in self.positions.values() if p.status == "OPEN"])
        
        # YALITILMIŞ BÜTÇE KONTROLÜ (Binance Kripto ve Alpaca Hisse birbirine karıştırılamaz)
        from core.config import settings
        
        # OTONOM KORUMA: Aynı varlıkta mükerrer pozisyon açılmasını engelle (Çift alım hatası)
        already_open = any(p.symbol == sym and p.status in ["OPEN", "PENDING_BROKER", "PENDING_CLOSE"] for p in self.positions.values())
        if already_open and not is_manual:
            logger.warning(f"[DUPLICATE PREVENTION] {sym} için zaten açık bir pozisyon mevcut. Bütçe ısrafını önlemek için yeni işlem reddedildi.")
            return None

        # ================================================================
        # 🛡️ YENİ KONTROL: Senaryo 4 - İntikam Karantinası (Cooldown)
        # ================================================================
        import time
        if sym in self.cooldown_list and not is_manual:
            if time.time() < self.cooldown_list[sym]:
                rem_min = int((self.cooldown_list[sym] - time.time()) / 60)
                logger.warning(f"🛡️ [COOLDOWN REJECT] {sym} karantinada! (Zararla kapandığı için intikam işlemi {rem_min} dk boyunca reddedildi.)")
                return None
            else:
                del self.cooldown_list[sym]
        # ================================================================

        if market == "CRYPTO":
            # Binance (Kripto) Bütçesi & Binance TR Max 4 Pozisyon Kotası
            is_btr_mode = getattr(settings, "binance_is_tr", False) or "TRY" in sym or sym.endswith("TRY")
            if live_tr:
                # GERÇEK Binance TR girişi: kâğıt defterden BAĞIMSIZ kota ve TL bütçe (tr_live_gate). Kur yoksa girilmez (sabit kur uydurulmaz).
                from services.engine import tr_live_gate as _trg
                _caps = _trg.live_capacity(self.positions.values())     # güncel kur + GERÇEK serbest TRY bakiyesi
                _rate = _caps["usdtry"]
                if _rate <= 0:
                    logger.warning(f"[TR LIVE] {sym}: USDT/TRY alınamadı; gerçek giriş reddedildi.")
                    return None
                max_pos = _caps["max_positions"]
                crypto_positions = _trg.live_positions(self.positions.values())
                open_count = len(crypto_positions)
                allocated = sum(p.nominal_value for p in crypto_positions)
                available = _caps["remaining_try"] / _rate              # USD; bakiye bilinmiyorsa 0 -> giriş reddedilir
            else:
                max_pos = settings.max_positions_for("CRYPTO")
                crypto_positions = [p for p in self.positions.values() if p.status in ["OPEN", "PENDING_BROKER", "PENDING_CLOSE"] and p.market == "CRYPTO" and settings.in_ledger(p)]
                open_count = len(crypto_positions)
                allocated = sum(p.nominal_value for p in crypto_positions)
                available = float(settings.crypto_paper_budget) - allocated

            # Kota dolu ve yeni muazzam fırsat varsa sıfır zararlı otonom rotasyon (YALNIZ kâğıt defterde; gerçek TR pozisyonu rotasyonla satılmaz)
            if open_count >= max_pos and not is_manual and not live_tr:
                try:
                    from services.risk_engine.rotation_engine import rotation_engine
                    rot_eval = rotation_engine.evaluate_rotation(
                        new_symbol=sym,
                        new_score=int(confidence_score or 92),
                        new_data=entry_indicators or {},
                        active_positions=crypto_positions
                    )
                    if rot_eval.get("rotate") and rot_eval.get("target_to_close"):
                        t_close = rot_eval["target_to_close"]
                        for cp in crypto_positions:
                            if cp.symbol == t_close and getattr(cp, "unrealized_pnl_pct", 0.0) >= 0.0:
                                logger.info(f"🔄 [OTONOM ROTASYON / SIFIR ZARAR]: {t_close} (+%{cp.unrealized_pnl_pct:.2f}) kârla kapatılıyor, yer muazzam aday {sym} için açılıyor.")
                                self.close_position(cp.id, "CLOSED_ROTATION_TAKE_PROFIT")
                                open_count -= 1
                                allocated -= cp.nominal_value
                                available = float(settings.crypto_paper_budget) - allocated
                                break
                    if open_count >= max_pos:
                        # Sıkı rotasyon (skor>=95, hacim>=3.5x) olmadıysa: durağan (süresinin yarısı geçti, hedefe ilerlemedi) ama KÂRDA/başabaş
                        # pozisyon yerine taze, kanıtlı (rütbe>=3, piyasa kapısı açık, katalizör çürümemiş) aday için yer açılabilir.
                        from services.engine.rank_bridge import get_row as _grow
                        st_eval = rotation_engine.evaluate_stall_rotation(sym, _grow(sym, max_age=300.0), crypto_positions)
                        if st_eval.get("rotate"):
                            for cp in crypto_positions:
                                if cp.symbol == st_eval["target_to_close"]:
                                    logger.info(f"🔄 [FIRSAT MALİYETİ ROTASYONU] {st_eval['reason']}")
                                    self.close_position(cp.id, "CLOSED_ROTATION_STALLED")
                                    open_count -= 1
                                    allocated -= cp.nominal_value
                                    available = float(settings.crypto_paper_budget) - allocated
                                    break
                except Exception as rot_e:
                    logger.warning(f"[ROTATION EVAL ERROR] {rot_e}")
        else:
            # Alpaca (Hisse) Bütçesi: Sınır 8 Bin Dolar
            # Kota tek kaynaktan (settings.max_positions_for); NASDAQ ve BIST ayrı sayılır.
            max_pos = settings.max_positions_for(market)
            stock_positions = [p for p in self.positions.values() if p.status in ["OPEN", "PENDING_BROKER", "PENDING_CLOSE"] and p.market == market]
            open_count = len(stock_positions)
            allocated = sum(p.nominal_value for p in stock_positions)
            available = float(settings.stock_budget_usd) - allocated

        # 🛡️ SEKTÖR DİVERSİFİKASYON KORUMASI:
        # Tek bir sektöre (örn: Yarıiletken/Çip) kümelenip aynı anda çöküş yaşamayı önle!
        SECTOR_MAP = {
            "AMD": "SEMICONDUCTOR", "NVDA": "SEMICONDUCTOR", "MRVL": "SEMICONDUCTOR",
            "SMCI": "SEMICONDUCTOR", "AVGO": "SEMICONDUCTOR", "INTC": "SEMICONDUCTOR", "QCOM": "SEMICONDUCTOR",
            "MU": "SEMICONDUCTOR", "AMAT": "SEMICONDUCTOR", "LRCX": "SEMICONDUCTOR", "KLAC": "SEMICONDUCTOR",
            "ASML": "SEMICONDUCTOR", "ARM": "SEMICONDUCTOR", "TXN": "SEMICONDUCTOR", "ADI": "SEMICONDUCTOR", "NXPI": "SEMICONDUCTOR",
            "STX": "HARDWARE", "WDC": "HARDWARE", "DELL": "HARDWARE", "HPQ": "HARDWARE",
            "CRWD": "CYBERSECURITY", "PANW": "CYBERSECURITY", "FTNT": "CYBERSECURITY", "ZS": "CYBERSECURITY",
            "AAPL": "TECH_CONSUMER", "MSFT": "TECH_SOFTWARE", "GOOGL": "TECH_INTERNET", "META": "TECH_SOCIAL",
            "AMZN": "TECH_ECOMMERCE", "TSLA": "AUTO_EV", "COST": "RETAIL", "PEP": "CONSUMER_DEFENSIVE"
        }
        sym_sector = SECTOR_MAP.get(sym, "OTHER")
        if sym_sector != "OTHER" and market != "CRYPTO" and not is_manual:
            same_sector_count = sum(
                1 for p in self.positions.values()
                if p.status in ["OPEN", "PENDING_BROKER"] and SECTOR_MAP.get(p.symbol, "OTHER") == sym_sector
            )
            if same_sector_count >= 2:
                logger.warning(f"🛡️ [SEKTÖR KORUMASI] {sym} ({sym_sector}) sektöründen zaten {same_sector_count} açık pozisyon var (Maks 2). Aşırı korelasyon riskini önlemek için işlem reddedildi.")
                return None
        
        if (open_count >= max_pos or available < 10.0 or capital > available) and not is_manual:
            msg = f"[{sym}] Bütçe veya Pozisyon Limiti dolu! İstenen: ${capital:.1f}, Serbest Nakit: ${available:.1f}. Emir reddedildi."
            logger.warning(msg)
            try:
                from services.engine.bot_thought_stream import bot_thought_stream
                bot_thought_stream.add_throttled("🚧 Kasa Limiti", sym, msg, "WARNING", cooldown_sec=120)
            except Exception:
                pass
            return None

        # %0.08 Slippage ile gerçek giriş fiyatı
        slip_rate = 0.0008
        raw_entry = curr_price * (1.0 + slip_rate) if side == "BUY" else curr_price * (1.0 - slip_rate)
        # Hassasiyet: 2 hane BE tetiğini (+%2) yuvarlamayla gevşetiyordu (2.51 -> 2.56 = +%1.99)
        import math as _m
        decimals = 2 if raw_entry >= 100.0 else (4 if raw_entry >= 1.0 else min(12, int(-_m.floor(_m.log10(max(raw_entry, 1e-12)))) + 4))
        entry_price = round(raw_entry, decimals)
        
        if qty_override and qty_override > 0:
            qty = round(qty_override, 8 if market == "CRYPTO" else 4)
            capital = round(qty * entry_price, 2)
        else:
            qty = round(capital / entry_price, 8 if market == "CRYPTO" else 4)
        if qty <= 0:
            logger.warning(f"[OPEN] {sym} miktar 0'a yuvarlandı (fiyat {entry_price}, sermaye {capital}). Reddedildi.")
            return None

        # TP/SL nihai hattı: kauçuk kalkan (ATR) + varlık arketipi (NEAR +%2 başa-baş direktifi dahil)
        # + net R:R tabanı. order_router boyutlandırmayı AYNI fonksiyonla yaptığı için risk sapmaz.
        from services.risk_engine.levels import finalize_levels, plan_for
        # Otonom girişte girişe uygun plan (ATR/sıkışma'dan türeyen TP/SL); manuel girişte kullanıcının seviyeleri korunur.
        _plan = None if is_manual else plan_for(sym)
        final_tp_pct, final_sl_pct, _lv = finalize_levels(sym, market, entry_price, atr_value, tp_pct, sl_pct, plan=_plan)
        be_dist_pct = _lv["be_pct"]
        sl_pct = final_sl_pct

        if side == "BUY":
            tp_price = round(entry_price * (1.0 + (final_tp_pct / 100.0)), decimals)
            sl_price = round(entry_price * (1.0 - (final_sl_pct / 100.0)), decimals)
            be_trigger = max(round(entry_price * (1.0 + (be_dist_pct / 100.0)), decimals),
                             entry_price * (1.0 + be_dist_pct / 100.0))   # yuvarlama BE eşiğini ASLA gevşetmesin
        else:
            tp_price = round(entry_price * (1.0 - (final_tp_pct / 100.0)), decimals)
            sl_price = round(entry_price * (1.0 + (final_sl_pct / 100.0)), decimals)
            be_trigger = round(entry_price * (1.0 - (be_dist_pct / 100.0)), decimals)

        pos_id = f"POS-{sym}-{int(time.time())}"
        pos = ActivePosition(
            id=pos_id,
            symbol=sym,
            market=market,
            side=side,
            entry_price=entry_price,
            current_price=entry_price,
            quantity=qty,
            nominal_value=capital,
            target_profit_price=tp_price,
            stop_loss_price=sl_price,
            break_even_trigger_price=be_trigger,
            highest_price_seen=entry_price,
            opened_at=datetime.now(timezone.utc).isoformat(),
            atr_value=atr_value,
            use_chandelier_exit=use_chandelier_exit,
            status=status,
            confidence_score=confidence_score,
            entry_indicators=entry_indicators or {},
            source="MANUEL" if is_manual else "OTONOM",
            # is_paper TEK yerde, oluşturulurken kararlaştırılır (eskiden TR override yüzünden PAPER modda False doğup broker'a hiç
            # gitmeyen 'gerçek' hayalet kayıtlar kalıyordu): gerçek TR girişi False; PAPER modda diğer kripto True; aksi halde ayar.
            is_paper=False if (market == "CRYPTO" and live_tr) else (True if (market == "CRYPTO" and settings.is_paper) else settings.paper_for(market)),
            tr_live=bool(live_tr and market == "CRYPTO")
        )
        # Dinamik çıkış yönetimi için giriş anı kaydı (plan, piyasa yönü, oynaklık); bkz. services/risk_engine/dynamic_exit.py
        try:
            from services.engine.rank_bridge import get_row as _gr
            _brow = _gr(sym, max_age=300.0) or {}
            pos.dx_entry_tape = _brow.get("tape") or "UNKNOWN"
            pos.dx_init_tp, pos.dx_init_sl = tp_price, sl_price
            pos.dx_hold = (_plan or {}).get("max_hold_min")
            pos.dx_atr_entry_pct = round(atr_value / entry_price * 100.0, 4) if atr_value and entry_price else None
            pos.dx_plan_used = bool(_lv.get("plan_used"))
            pos.dx_entry_tier = int(_brow.get("tier") or 0)
        except Exception:
            pass
        try:   # kaynak defteri: giriş anı rejim/DYL sırası/faz (kapanışta MANUEL-OTONOM-GÖLGE ayrı ölçülür; services/engine/source_ledger.py)
            from services.engine.source_ledger import entry_context as _ec
            pos.entry_ctx = _ec(sym)
        except Exception:
            pass

        # Broker emri: Kripto (CRYPTO) işlemleri order_router.py TWAP motoru tarafından yönetilir.
        # Hisse senetleri (NASDAQ) için Alpaca'ya lokal olarak emir iletilir.
        # Çift emir (ghost trade) önlemek için kripto broker çağrısı buradan yapılmaz.
        from core.markets import classify_market as _cm1
        is_crypto_pos = _cm1(sym) == "CRYPTO"
        if market in ["NASDAQ"] and not is_crypto_pos:
            try:
                from services.broker.factory import get_broker
                from core.config import settings
                is_paper = settings.alpaca_paper
                broker = get_broker("ALPACA", paper=is_paper)
                    
                if broker and getattr(broker, 'api', None):
                    # P1 KONSEY DÜZELTMESİ: 3x Exponential Backoff Retry
                    # Ağ gecikmesi/API timeout nedeniyle kaybedilen emirleri önler
                    res = {"status": "error", "message": "retry_exhausted"}
                    for _retry in range(3):
                        try:
                            res = broker.place_bracket_order(
                                symbol=sym,
                                side=side,
                                qty=qty,
                                take_profit_price=tp_price,
                                stop_loss_price=sl_price,
                                limit_price=entry_price
                            )
                            if res.get("status") == "success":
                                break  # Başarılı, döngüden çık
                            logger.warning(f"[BROKER RETRY {_retry+1}/3] {sym} emir reddedildi: {res.get('message','?')} — tekrar denenecek.")
                        except Exception as _re:
                            logger.warning(f"[BROKER RETRY {_retry+1}/3] {sym} exception: {_re}")
                            res = {"status": "error", "message": str(_re)}
                        if _retry < 2:
                            import time as _bt; _bt.sleep(2 ** _retry)  # 0s, 2s, 4s

                    if res.get("status") == "success":
                        pos.broker_order_id = res.get("order_id")
                        pos.status = "OPEN"
                        logger.info(f"[BROKER ALPACA] {sym} emir başarıyla iletildi. OrderID: {res.get('order_id')}. Statü OPEN olarak güncellendi.")
                    else:
                        err_msg = res.get("message", "?")
                        if not is_paper:
                            msg = f"[ALPACA REJECTED - LIVE] {sym}: {err_msg}. Pozisyon açılmadı."
                            logger.error(msg)
                            try:
                                from services.engine.bot_thought_stream import bot_thought_stream
                                bot_thought_stream.add_throttled("❌ Broker Reddi", sym, msg, "ERROR", cooldown_sec=10)
                            except Exception:
                                pass
                            return None
                        else:
                            logger.warning(f"[BROKER REJECTED - PAPER] {sym}: {err_msg}. Lokal (sanal) pozisyon açılıyor.")
                else:
                    logger.warning(f"[SIMULATION] {sym}: Alpaca API bağlantısı yok. Lokal pozisyon açılıyor.")
            except Exception as e:
                from core.config import settings
                is_paper = settings.alpaca_paper
                if not is_paper:
                    msg = f"[BROKER HATA - LIVE] {sym} Alpaca iletimi başarısız: {e}. Pozisyon açılmadı."
                    logger.error(msg)
                    try:
                        from services.engine.bot_thought_stream import bot_thought_stream
                        bot_thought_stream.add_throttled("❌ Alpaca Hatası", sym, msg, "ERROR", cooldown_sec=10)
                    except Exception:
                        pass
                    return None
                else:
                    logger.warning(f"[BROKER HATA - PAPER] {sym} Alpaca bağlantısı başarısız: {e}. Lokal pozisyon açılıyor.")
        elif is_crypto_pos:
            logger.info(f"[CRYPTO BROKER] {sym}: Broker emri order_router TWAP motoruna devredildi (Çift Emir Koruması AKTİF).")

        self.positions[pos_id] = pos
        self.save_state()
        return pos

    def _take_partial_profit(self, pos_id: str, ratio: float = 0.50):
        """
        KÂR KİLİDİ: TP mesafesinin %33'üne ulaşan pozisyonlarda %50 kısmi kâr alır,
        kalan pozisyonu Başa Baş (Break-Even) noktasına kilitleyerek cüretkar şekilde
        kalan kârı büyütmeye devam eder (sermaye asla tekrar zarara dönmez).
        """
        from services.engine.ha_manager import ha_manager
        if not ha_manager.is_leader:
            logger.warning(f"💤 [HA STANDBY] Kısmi kâr alma kararı verildi (pos_id: {pos_id}), ancak bu Node LİDER olmadığı için broker emri gönderilmiyor.")
            return

        pos = self.positions.get(pos_id)
        if pos is not None and LiveTradeManager._user_order_hold(self, pos, "PARTIAL_TP"):
            return                                        # kullanıcı yönetiminde: kısmi satış da yapılmaz
        if not pos or pos.status != "OPEN" or pos.partial_profit_taken or getattr(pos, '_is_partial_locked', False):
            return
        
        # Borsa reddettiyse 10 dk tekrar deneme (her döngüde aynı başarısız emir + log seli olmasın)
        if time.time() - float(getattr(pos, "partial_fail_ts", 0.0) or 0.0) < 600.0:
            return

        # RACE CONDITION (Duplicate Kayıt) Kilidi
        pos._is_partial_locked = True

        curr_price = self.market_prices.get(pos.symbol, {}).get("price", pos.current_price)
        if curr_price <= 0 or pos.quantity <= 0:
            pos._is_partial_locked = False
            return

        close_qty = round(pos.quantity * ratio, 4)
        if close_qty <= 0 or close_qty >= pos.quantity:
            logger.warning(f"[BUG FIX] Kısmi kâr iptal edildi. close_qty ({close_qty}) mantıksız. Mevcut qty: {pos.quantity}")
            pos._is_partial_locked = False        # kilit açık kalırsa bu pozisyonda bir daha kısmi kâr alınamıyordu
            return

        if pos.side == "BUY":
            gross_pnl = round(close_qty * (curr_price - pos.entry_price), 2)
        else:
            gross_pnl = round(close_qty * (pos.entry_price - curr_price), 2)

        is_sim = settings.trading_mode == "SIMULATION" or pos.status == "SHADOW_OPEN"
        if is_sim:
            total_comm = 0.0
        else:
            comm_details = self.calculate_alpaca_commission(pos.symbol, pos.market, pos.entry_price, curr_price, close_qty, round(close_qty * pos.entry_price, 2))
            total_comm = comm_details["total_commission"]
        net_pnl = round(gross_pnl - total_comm, 2)

        # Broker: kısmi satış emri. Kâğıt kripto pozisyonda broker'a HİÇ gidilmez (aynı coindeki gerçek bakiye satılırdı).
        # Gerçek rotada emir başarısızsa yerel miktar ve kâr DEĞİŞMEZ (eskiden 'best-effort': hata yutulup kâr defterine yazılıyordu).
        if pos.market in ["NASDAQ", "CRYPTO"] and not _sim_crypto(pos):
            sent, err = False, None
            try:
                from services.broker.factory import get_broker
                target_broker_name = "BINANCE" if pos.market == "CRYPTO" else "ALPACA"
                broker = get_broker(target_broker_name)   # paper/live tek yerden (settings.paper_for) çözülür

                if target_broker_name == "BINANCE" and broker and getattr(broker, 'client', None):
                    rel = _release_backup_stop(pos, broker)          # yedek borsa stopu coinleri kilitler: önce kaldır
                    if rel["state"] in ("filled", "error"):
                        raise RuntimeError(f"yedek borsa stopu {rel['state']} (kısmi satış yapılmadı; senkron ele alır)")
                    res = broker.place_market_order(pos.symbol, "SELL" if pos.side == "BUY" else "BUY", close_qty)
                    sent = isinstance(res, dict) and res.get("status") == "success"
                    err = None if sent else (res or {}).get("message")
                    exq = float((res or {}).get("executed_qty") or 0.0) if sent else 0.0
                    if sent and 0.0 < exq < close_qty:          # borsada daha az doldu: muhasebe GERÇEK dolum kadar
                        logger.warning(f"[KÂR KİLİDİ] {pos.symbol} kısmi doldu: {exq} / {close_qty}")
                        close_qty = exq
                        ratio = close_qty / pos.quantity
                        gross_pnl = round(close_qty * ((curr_price - pos.entry_price) if pos.side == "BUY" else (pos.entry_price - curr_price)), 2)
                        if not is_sim:
                            total_comm = self.calculate_alpaca_commission(pos.symbol, pos.market, pos.entry_price, curr_price, close_qty,
                                                                          round(close_qty * pos.entry_price, 2))["total_commission"]
                        net_pnl = round(gross_pnl - total_comm, 2)
                elif target_broker_name == "ALPACA" and broker and getattr(broker, 'api', None):
                    tif = "day"
                    broker.api.submit_order(
                        symbol=broker._format_symbol(pos.symbol),
                        qty=str(close_qty),
                        side="sell" if pos.side == "BUY" else "buy",
                        type="market",
                        time_in_force=tif,
                    )
                    sent = True
                else:
                    err = "broker bağlantısı yok"
            except Exception as e:
                err = str(e)
            if not sent:
                logger.error(f"🚨 [KÂR KİLİDİ İPTAL] {pos.symbol} kısmi satış borsada GERÇEKLEŞMEDİ ({err}). "
                             f"Yerel miktar/kâr değiştirilmedi; pozisyon olduğu gibi izlenmeye devam ediyor.")
                pos._is_partial_locked = False
                pos.partial_fail_ts = time.time()
                return

        net_usd = self._pnl_to_usd(pos, net_pnl)
        self.realized_pnl = round(self.realized_pnl + net_usd, 2)
        self.total_commissions_paid = round(self.total_commissions_paid + total_comm, 2)
        pos.quantity = round(pos.quantity - close_qty, 4)
        pos.nominal_value = round(pos.nominal_value * (1 - ratio), 2)
        pos.partial_profit_taken = True

        # Kalan pozisyonu Başa Baş noktasına kilitle (sermaye bir daha zarara dönmesin)
        pos.break_even_activated = True
        be_price = round(pos.entry_price * 1.002, 8) if pos.side == "BUY" else round(pos.entry_price * 0.998, 8)
        moved = False
        if pos.side == "BUY" and be_price > pos.stop_loss_price:
            pos.stop_loss_price = be_price
            moved = True
        elif pos.side == "SELL" and be_price < pos.stop_loss_price:
            pos.stop_loss_price = be_price
            moved = True
        if moved:
            try:
                from services.broker.factory import get_broker
                b_name = "BINANCE" if pos.market == "CRYPTO" else "ALPACA"
                broker = get_broker(b_name)
                if not _sim_crypto(pos):
                    broker.update_bracket_orders(pos.symbol, take_profit_price=pos.target_profit_price, stop_loss_price=pos.stop_loss_price)
            except Exception as e:
                logger.error(f"[BRACKET UPDATE ERROR] {e}")

        today = datetime.now(TRT).strftime("%Y-%m-%d")
        if today not in self.daily_stats:
            self.daily_stats[today] = {"net_pnl": 0.0, "commissions": 0.0, "trades": 0}
        self.daily_stats[today]["net_pnl"] = round(self.daily_stats[today]["net_pnl"] + net_usd, 2)
        self.daily_stats[today]["commissions"] = round(self.daily_stats[today]["commissions"] + total_comm, 2)

        trade_log = {
            "pos_id": pos.id,
            "symbol": pos.symbol,
            "market": pos.market,
            "side": pos.side,
            "entry_price": pos.entry_price,
            "exit_price": curr_price,
            "quantity": close_qty,
            "gross_pnl": gross_pnl,
            "alpaca_commission": total_comm,
            "net_pnl": net_pnl,
            "reason": "PARTIAL_TP_LOCK",
            "opened_at": pos.opened_at,
            "closed_at": datetime.now(TRT).strftime("%Y-%m-%d %H:%M:%S"),
            "trade_mode": settings.trading_mode
        }
        try:   # kaynak defteri yüklenemese bile kapanış (geçmiş/DB/save_state) yarıda kalmaz
            from services.engine.source_ledger import record_close as _rc
            _rc(pos, trade_log)
        except Exception:
            pass
        self.trade_history.insert(0, trade_log)
        db_manager.insert_trade_history(trade_log)
        self.save_state()

        logger.info(f"💰 [KÂR KİLİDİ] {pos.symbol} TP mesafesinin %33'üne ulaştı. %{int(ratio*100)} kısmi kâr alındı (Net: ${net_pnl}). Kalan {pos.quantity} adet Başa Baş'a kilitlendi.")

    def check_and_cancel_stale_orders(self):
        """
        Alpaca'da 'askıda' (pending/open) kalan emirleri kontrol eder.
        Eğer bir limit emri 5 dakikadan uzun süredir gerçekleşmemişse iptal eder ve vazgeçer.
        Özellikle Piyasa Öncesi / Sonrası (Pre/Post Market) için çok kritiktir.
        """
        try:
            from services.broker.factory import get_broker
            from core.config import settings
            
            broker = get_broker("ALPACA")
            
            if not broker or not broker.api:
                return

            open_orders = broker.api.list_orders(status="open")
            if not open_orders:
                return

            now = datetime.now(timezone.utc)
            for order in open_orders:
                # Alpaca order.submitted_at is a datetime object
                try:
                    if hasattr(order, 'submitted_at') and order.submitted_at:
                        submitted = order.submitted_at
                        diff = (now - submitted).total_seconds() / 60.0
                        if diff >= 5.0:  # 5 dakikadan fazla askıda kaldıysa
                            logger.info(f"⏳ [STALE ORDER CANCELED] Emir 5 dakikadır dolmadı. İptal ediliyor (Vazgeçildi): {order.symbol} (Süre: {diff:.1f} dk)")
                            broker.api.cancel_order(order.id)
                            
                            # Kapanan emri hafızadan da (memory) kapat / sil
                            sym = order.symbol.replace('/', '')
                            matched_pos = None
                            for pid, p in self.positions.items():
                                if p.symbol == sym and p.status == "OPEN":
                                    matched_pos = p
                                    break
                            
                            if matched_pos:
                                self.close_position(matched_pos.id, "CANCELED_TIMEOUT")
                except Exception as e:
                    logger.warning(f"Askıda emir iptalinde hata (ID: {order.id}): {e}")

        except Exception as err:
            logger.error(f"[Stale Orders Check Error] {err}")

    def sync_backup_stops(self):
        """Dakikalık: her gerçek Binance TR pozisyonu için borsa tarafı yedek stopu kur/taşı/doğrula; borsada dolduysa kapat."""
        if not getattr(settings, "tr_backup_stop_enabled", False) or not getattr(settings, "binance_is_tr", False):
            return
        try:
            from services.engine.ha_manager import ha_manager
            if not ha_manager.is_leader:
                return
        except Exception:
            pass
        from services.broker import tr_backup_stop
        from services.broker.factory import get_broker
        broker = get_broker("BINANCE")
        client = getattr(broker, "client", None)
        if client is None or not getattr(broker, "is_tr", False):
            return
        changed = False
        for pos in list(self.positions.values()):
            if not tr_backup_stop.eligible(pos) or getattr(pos, "_is_close_locked", False) or getattr(pos, "_is_partial_locked", False):
                continue
            try:
                with _BACKUP_STOP_LOCK:
                    if not tr_backup_stop.eligible(pos) or getattr(pos, "_is_close_locked", False):
                        continue                      # kilit beklenirken pozisyon kapanmaya girdi
                    res = tr_backup_stop.sync_one(client, pos, float(settings.tr_backup_stop_buffer_pct))
            except Exception as e:
                logger.error(f"[YEDEK STOP] {pos.symbol} senkron hatası: {e}")
                continue
            act = res.get("action")
            if act == "filled":
                logger.warning(f"🛡️ [YEDEK STOP] {pos.symbol} borsa stopu DOLDU ({res.get('executed_qty')} @ {res.get('avg_price')} TRY): "
                               f"pozisyon kapatılıyor (borsaya ikinci satış gitmez).")
                self.close_position(pos.id, "CLOSED_SL_BORSA")
                changed = True
            elif act in ("placed", "replaced"):
                changed = True
            elif act in ("skipped", "error") and res.get("why") != getattr(pos, "_backup_last_skip", None):
                pos._backup_last_skip = res.get("why")          # aynı neden her dakika tekrar loglanmaz
                (logger.error if act == "error" else logger.info)(f"[YEDEK STOP] {pos.symbol} borsa stopu: {act} — {res.get('why')}")
        if changed:
            self.save_state()

    def resolve_offline_close(self, pos: "ActivePosition") -> tuple:
        """Broker'da artık olmayan NASDAQ pozisyonu: gerçekten dolmuş bir çıkış (WS olayı kaçmış TP/SL ya da admin'in Alpaca'da elle
        kapatması) mı, hiç dolmamış hayalet mi? Dolum varsa (CLOSED_BY_BROKER_TP_SL_OR_MANUAL, gerçek dolum fiyatı), yoksa
        (CLOSED_OFFLINE_SYNC, None). Eskiden hepsi CLOSED_OFFLINE_SYNC + yereldeki son fiyat + komisyonsuz yazılıyordu."""
        try:
            from services.broker.alpaca_client import alpaca_client
            fill = alpaca_client.last_exit_fill(pos.symbol, pos.side, pos.opened_at)
            if fill:
                return "CLOSED_BY_BROKER_TP_SL_OR_MANUAL", float(fill["price"])
        except Exception as e:
            logger.error(f"[OFFLINE CLOSE] {pos.symbol} son dolum sorgulanamadı: {e}")
        return "CLOSED_OFFLINE_SYNC", None

    def _user_order_hold(self, pos: "ActivePosition", reason: str) -> bool:
        """True: kapatma/satış UYGULANMAZ. Gerçek TR varlığında kullanıcının borsada kendi satış emri varsa (botun yedek stopu hariç)
        varlık kalıcı olarak 'kullanıcı yönetiminde' işaretlenir; emir sonradan iptal edilse de bot satmaz (services/broker/user_order_hold.py)."""
        from services.broker import user_order_hold as uoh
        if not uoh.applies(pos, reason):
            return False
        if not getattr(pos, "user_managed", False):
            try:
                from services.broker.factory import get_broker
                cl = getattr(get_broker("BINANCE"), "client", None)
                if cl is None or not hasattr(cl, "get_open_orders"):
                    return False
                orders = uoh.user_sell_orders(cl.get_open_orders(pos.symbol), getattr(pos, "backup_stop_order_id", None))
            except Exception as e:
                logger.warning(f"[KULLANICI EMRİ] {pos.symbol} açık emirler okunamadı ({e}); normal akış.")
                return False
            if not orders:
                return False
            pos.user_managed = True
            pos.user_orders = orders
            pos.user_managed_since = datetime.now(timezone.utc).isoformat()
            desc = ", ".join("%s @ %s" % (o["qty"], o["price"]) for o in orders)
            logger.warning(f"👤 [KULLANICI EMRİ] {pos.symbol}: borsada kullanıcının satış emri var ({desc}). "
                           f"Bot bu varlığı SATMAYACAK ({reason} uygulanmadı); yalnız izlenir.")
        changed = False
        if pos.status == "PENDING_CLOSE":
            pos.status = "OPEN"
            pos.held_close_reason = getattr(pos, "pending_close_reason", "") or reason
            pos.pending_close_reason = ""
            pos.close_error = ""
            changed = True
        elif not getattr(pos, "held_close_reason", ""):
            pos.held_close_reason = reason
            changed = True
        if changed:
            self.save_state()
        return True

    def _sync_user_managed(self) -> None:
        """Kullanıcı yönetimindeki TR kayıtları: borsadaki emirleri tazele; bakiye art arda doğrulanmış okumalarda yoksa (kullanıcının
        emri doldu) kaydı kapat. Borsaya emir GİTMEZ (CLOSED_BY_BROKER_TP_SL_OR_MANUAL). Hesap okunamazsa hiçbir şey kapanmaz."""
        from services.broker import user_order_hold as uoh
        held = [p for p in self.positions.values() if p.status == "OPEN" and getattr(p, "user_managed", False)]
        if not held:
            return
        from services.broker.factory import get_broker
        cl = getattr(get_broker("BINANCE"), "client", None)
        if cl is None:
            return
        acc = cl.get_account()
        bals = acc.get("balances") if isinstance(acc, dict) else None
        if not bals:
            return                                        # boş/bozuk yanıt kanıt sayılmaz
        have = {str(b.get("asset", "")).upper(): float(b.get("free") or 0.0) + float(b.get("locked") or 0.0) for b in bals}
        for p in held:
            q = have.get(_base_of(p.symbol), 0.0)
            if uoh.vanished(p.quantity, q):
                p.user_vanish_strikes = int(getattr(p, "user_vanish_strikes", 0) or 0) + 1
                if p.user_vanish_strikes >= uoh.VANISH_STRIKES:
                    px = uoh.exit_price_for_vanished(p, self.market_prices.get(p.symbol, {}).get("price", p.current_price))
                    logger.warning(f"👤 [KULLANICI EMRİ] {p.symbol} borsada artık yok (kullanıcının emri doldu ya da elle satıldı): "
                                   f"kayıt kapatılıyor @ {px} (borsaya emir gönderilmedi).")
                    self.close_position(p.id, "CLOSED_BY_BROKER_TP_SL_OR_MANUAL", exit_price=px)
                continue
            p.user_vanish_strikes = 0
            try:
                fresh = uoh.user_sell_orders(cl.get_open_orders(p.symbol), getattr(p, "backup_stop_order_id", None))
                if fresh:
                    p.user_orders = fresh                 # son görülen emir (dolum fiyatı tahmini için) korunur
            except Exception:
                pass

    def close_position(self, pos_id: str, reason: str = "MANUAL_CLOSE", exit_price: Optional[float] = None) -> Optional[Dict[str, Any]]:
        # [KARARGAH DÜZELTMESİ] Tekil VPS sunucusunda High Availability kilit mekanizması TP/SL çıkışlarını engelliyordu. Bypass edildi.
        # from services.engine.ha_manager import ha_manager
        # if not ha_manager.is_leader and reason != "MANUAL_CLOSE":
        #     logger.warning(f"💤 [HA STANDBY] Pozisyon kapatma kararı verildi ({reason}), ancak bu Node LİDER olmadığı için işlem uygulanmıyor.")
        #     return None

        if pos_id not in self.positions:
            return None
        pos = self.positions[pos_id]
        # PENDING_CLOSE da kapatılabilir: askıdaki kapatmaları yeniden deneyen kuyruk (sync_with_broker) eskiden
        # bu satırda her seferinde None dönüp HİÇ çalışmıyordu.
        if pos.status not in ("OPEN", "PENDING_CLOSE") or getattr(pos, '_is_close_locked', False):
            return None
        # KULLANICI EMRİ KORUMASI (29 Eki, kullanıcı kararı): borsada kullanıcının kendi satış emri olan gerçek TR varlığını bot SATMAZ.
        if LiveTradeManager._user_order_hold(self, pos, reason):
            return None
            
        # Çift kapanışı ve duplicate kaydı engellemek için kilit
        pos._is_close_locked = True

        curr_price = self.market_prices.get(pos.symbol, {}).get("price", pos.current_price)
        if exit_price and exit_price > 0:             # broker'ın bildirdiği GERÇEK dolum fiyatı (WS dolum olayı / son dolum sorgusu)
            curr_price = float(exit_price)
        if pos.side == "BUY":
            gross_pnl = round(pos.quantity * (curr_price - pos.entry_price), 2)
        else:
            gross_pnl = round(pos.quantity * (pos.entry_price - curr_price), 2)

        # 🚨 BROKER-SIDE LIQUIDATION 🚨
        # Pozisyon broker'da ZATEN kapalı -> broker'a kapatma GİTMEZ (aynı sembolde sonradan açılmış yeni pozisyonu satabilirdi):
        # CLOSED_OFFLINE_SYNC (hayalet) ve CLOSED_BY_BROKER_TP_SL_OR_MANUAL (broker TP/SL ya da admin'in borsada kapatması dolmuş).
        if pos.market in ["NASDAQ", "CRYPTO"] and not pos.id.startswith("SHADOW") and reason not in BROKER_ALREADY_CLOSED and not _sim_crypto(pos):
            try:
                from services.broker.factory import get_broker
                # (yerel yeniden-import kaldırıldı: modül düzeyindeki logger/settings kullanılır)
                target_broker_name = "BINANCE" if pos.market == "CRYPTO" else "ALPACA"
                broker = get_broker(target_broker_name)   # paper/live tek yerden (settings.paper_for) çözülür
                
                if broker and getattr(broker, 'api', None) or (target_broker_name == "BINANCE" and getattr(broker, 'client', None)):
                    # Binance: YALNIZ botun pozisyon miktarı satılır (kullanıcının aynı coindeki diğer bakiyesine dokunulmaz)
                    if target_broker_name == "BINANCE":
                        # YEDEK BORSA STOPU: satmadan önce kaldır (coinler emirde kilitliyken satış 'serbest bakiye yok' diye askıda
                        # kalırdı). Borsada ZATEN dolduysa ikinci kez SATILMAZ; kapanış gerçek dolum fiyatıyla yazılır.
                        rel = _release_backup_stop(pos, broker)
                        if rel["state"] == "error":
                            logger.error(f"🚨 [YEDEK STOP] {pos.symbol} borsa stopu iptal edilemedi -> satış yapılmadı, PENDING_CLOSE.")
                            pos.close_error = "yedek borsa stopu iptal edilemedi"
                            pos.status = "PENDING_CLOSE"
                            if reason != "RETRY_PENDING_CLOSE":
                                pos.pending_close_reason = reason
                            pos._is_close_locked = False
                            self.save_state()
                            return None
                        if rel["state"] == "filled":
                            fill_px = float(rel.get("avg_price") or 0.0) / float(getattr(pos, "backup_stop_scale", 1.0) or 1.0)
                            if fill_px > 0:
                                curr_price = fill_px
                                gross_pnl = round(pos.quantity * ((curr_price - pos.entry_price) if pos.side == "BUY" else (pos.entry_price - curr_price)), 2)
                            pos.backup_stop_order_id = None
                            logger.warning(f"🛡️ [YEDEK STOP] {pos.symbol} borsada stop ile satılmıştı ({rel.get('executed_qty')} adet @ "
                                           f"{rel.get('avg_price')} TRY): bot ikinci kez satmadı.")
                            close_res = {"status": "success", "exchange_stop": True}
                        else:
                            if float(rel.get("executed_qty") or 0.0) > 0:     # iptalden önce borsada kısmen satılmış: kalan kadar sat
                                pos.quantity = round(max(0.0, pos.quantity - float(rel["executed_qty"])), 8)
                                logger.error(f"🚨 [YEDEK STOP] {pos.symbol} iptalden önce {rel['executed_qty']} adet borsada satılmıştı; kalan {pos.quantity} satılıyor.")
                            close_res = broker.close_position(pos.symbol, qty=pos.quantity)
                    else:
                        close_res = broker.close_position(pos.symbol)
                    if close_res.get("status") == "partial" and target_broker_name == "BINANCE":
                        # Kısmi dolum: satılan kadar düş, kalan için PENDING_CLOSE (yeniden denenecek); yerelde 'kapandı' yazma
                        exq = float(close_res.get("executed_qty") or 0.0)
                        pos.quantity = round(max(0.0, pos.quantity - exq), 8)
                        pos.close_error = close_res.get("message")
                        logger.error(f"🚨 [BINANCE KISMİ KAPATMA] {pos.symbol}: {close_res.get('message')} -> kalan {pos.quantity} PENDING_CLOSE.")
                        pos.status = "PENDING_CLOSE"
                        if reason != "RETRY_PENDING_CLOSE":
                            pos.pending_close_reason = reason
                        pos._is_close_locked = False
                        self.save_state()
                        return None
                    # (yerel yeniden-import kaldırıldı: modül düzeyindeki logger/settings kullanılır)
                    if close_res.get("status") == "success":
                        # Eğer Alpaca, emri sıraya almışsa (Piyasa Kapalıysa), geçmişe taşıma
                        order_obj = close_res.get("closed_position")
                        order_status = getattr(order_obj, 'status', None) if order_obj else None
                        if not order_status and isinstance(order_obj, dict):
                            order_status = order_obj.get("status")
                            
                        order_status = str(order_status).lower().split(".")[-1] if order_status is not None else None
                        if target_broker_name == "ALPACA" and order_status in ["accepted", "new", "pending_new", "queued", "held", "pending_replace", "accepted_for_bidding"]:
                            logger.info(f"⏳ [ALPACA QUEUE] {pos.symbol} Market kapalı. Kapatma emri askıya alındı (Durum: {order_status}). Geçmişe aktarılmıyor.")
                            pos.status = "PENDING_CLOSE"
                            if reason != "RETRY_PENDING_CLOSE":
                                pos.pending_close_reason = reason
                            pos._is_close_locked = False  # Daha sonra kontrol edilebilmesi için
                            self.save_state()
                            return None
                            
                        logger.info(f"✅ [ALPACA SYNC] {pos.symbol} pozisyonu başarıyla kapatıldı (Neden: {reason}).")
                    else:
                        logger.warning(f"⚠️ [ALPACA SYNC WARN] {pos.symbol} kapatılamadı (Zaten kapanmış olabilir): {close_res.get('message')}")
                        if (target_broker_name == "BINANCE" and close_res.get("status") == "error"
                                and not getattr(pos, "is_paper", True)):
                            # Gerçek Binance kapatması BAŞARISIZ: yerelde "kapandı" yazıp bütçeyi serbest bırakma
                            # (coin borsada kalırdı). Kuyruğa al, sync_with_broker yeniden denesin.
                            logger.error(f"🚨 [BINANCE KAPATMA HATASI] {pos.symbol}: {close_res.get('message')} -> PENDING_CLOSE (yeniden denenecek).")
                            pos.close_error = close_res.get("message")
                            pos.status = "PENDING_CLOSE"
                            if reason != "RETRY_PENDING_CLOSE":
                                pos.pending_close_reason = reason
                            pos._is_close_locked = False
                            self.save_state()
                            return None
                        if target_broker_name == "ALPACA" and "closed" in str(close_res.get("message", "")).lower():
                            logger.info(f"⏳ [ALPACA QUEUE] {pos.symbol} Market kapalı bildirimi alındı. Lokal pozisyon korunuyor.")
                            pos.status = "PENDING_CLOSE"
                            if reason != "RETRY_PENDING_CLOSE":
                                pos.pending_close_reason = reason
                            pos._is_close_locked = False
                            self.save_state()
                            return None
                    
                    # Eğer pozisyon Alpaca'ya yansımamışsa (PENDING LIMIT durumundaysa), o askıda kalan emri bulup iptal et:
                    if target_broker_name == "ALPACA":
                        try:
                            open_orders = broker.api.list_orders(status='open')
                            formatted_sym = broker._format_symbol(pos.symbol)
                            for o in open_orders:
                                if broker._format_symbol(o.symbol) == formatted_sym:
                                    broker.api.cancel_order(o.id)
                                    logger.info(f"🗑️ [ALPACA CLEANUP] {pos.symbol} için askıda kalan açık emir ({o.id}) iptal edildi.")
                        except Exception as cancel_err:
                            logger.warning(f"[ALPACA CLEANUP WARN] {pos.symbol} açık emirleri iptal edilemedi: {cancel_err}")
                        
            except Exception as e:
                logger.warning(f"[BROKER KAPATMA HATA] {pos.symbol} kapatma/iptal hatası: {e}")
                if not getattr(pos, "is_paper", True):
                    logger.error(f"🚨 [KAPATMA İSTİSNASI] {pos.symbol} gerçek rotada kapatılamadı -> PENDING_CLOSE (yeniden denenecek).")
                    pos.status = "PENDING_CLOSE"
                    if reason != "RETRY_PENDING_CLOSE":
                        pos.pending_close_reason = reason
                    pos._is_close_locked = False
                    self.save_state()
                    return None

        # Alpaca Doğrusal Komisyon
        # KURAL: CLOSED_OFFLINE_SYNC, SHADOW veya SIMULATION kaynakli kapanislarda
        # komisyon HESAPLANMAZ — gercek Alpaca dolumu olmayan islemlere komisyon uygulanamaz.
        COMMISSION_EXEMPT_REASONS = {
            "CLOSED_OFFLINE_SYNC", "SHADOW_CLOSED", "SIMULATION_CLOSE",
            "SYNC_CLOSE", "OFFLINE_SYNC", "MANUAL_SYNC"
        }
        is_simulation_mode = getattr(__import__('core.config', fromlist=['settings']).settings, 'trading_mode', '') == 'SIMULATION'

        if reason in COMMISSION_EXEMPT_REASONS or is_simulation_mode or pos.status == "SHADOW_OPEN":
            total_comm = 0.0
            net_pnl = round(gross_pnl, 2)
        else:
            comm_details = self.calculate_alpaca_commission(pos.symbol, pos.market, pos.entry_price, curr_price, pos.quantity, pos.entry_price * pos.quantity)
            total_comm = comm_details["total_commission"]
            net_pnl = round(gross_pnl - total_comm, 2)


        # [R10] İDEMPOTENT: aynı pozisyon daha önce günlüğe yazıldıysa İKİNCİ kez PnL/komisyon/kayıt eklenmez
        # (yeniden başlatma + bekleyen kapatma kuyruğu aynı kaydı iki kez kapatıp zararı iki kez sayıyordu).
        if any(t.get("pos_id") == pos.id and not str(t.get("reason", "")).startswith("PARTIAL") for t in self.trade_history[:500]):
            logger.warning(f"[ÇİFT KAPANIŞ ENGELLENDİ] {pos.symbol} ({pos.id}) zaten günlükte: ikinci kayıt/PnL eklenmedi.")
            pos.status = reason if str(reason).startswith("CLOSED") else "CLOSED_DUPLICATE"
            pos._is_close_locked = False
            self.save_state()
            return None

        pos.status = reason
        pos.unrealized_pnl = net_pnl
        pos.commission_fees = total_comm
        
        # 🔔 SESLİ UYARI ALARMI (VICTORY / FAIL) 🔔
        if reason in ["CLOSED_TP", "CLOSED_SL", "CLOSED_TRAILING"]:
            def _play_alarm():
                try:
                    import winsound, time
                    # Melodi SONUCA göre seçilir: eskiden adında TP/TRAILING geçen her kapanışta (zararla biten CLOSED_TRAILING dahil) zafer çalıyordu.
                    if net_pnl > 0:
                        # 🎺 ZAFER MÜZİĞİ (Super Mario 1-UP Stili)
                        winsound.Beep(1000, 150)
                        winsound.Beep(1200, 150)
                        winsound.Beep(1500, 150)
                        winsound.Beep(2000, 500)
                        time.sleep(0.3)
                        winsound.Beep(2000, 500)
                    else:
                        # 📉 HÜZÜN MÜZİĞİ (Başarısızlık / Stop Loss Stili)
                        winsound.Beep(600, 300)
                        winsound.Beep(500, 300)
                        winsound.Beep(400, 300)
                        winsound.Beep(300, 1000)
                except Exception:
                    pass
            import threading
            threading.Thread(target=_play_alarm, daemon=True).start()
            
        # Kesinleşmiş Gerçekleşen Net PnL Güncellemesi (TRY kotalı ise USD'ye çevrilmeden eklenmez)
        net_usd = self._pnl_to_usd(pos, net_pnl)
        self.realized_pnl = round(self.realized_pnl + net_usd, 2)
        
        # ================================================================
        # 🛡️ YENİ KONTROL: Senaryo 4 - İntikam & Döngü Karantinası (Cooldown)
        # ================================================================
        import time
        if net_pnl < 0:
            self.cooldown_list[pos.symbol] = time.time() + (15 * 60)
            logger.warning(f"🛡️ [COOLDOWN] {pos.symbol} pozisyonu {net_pnl} zararla kapandı ({reason}). Tekrarlı hayalet açılış ve intikam önlemi olarak 15 dk karantinaya alındı.")
        # ================================================================

        self.total_commissions_paid = round(self.total_commissions_paid + total_comm, 2)

        # Günlük istatistiklere ekle
        today = datetime.now(TRT).strftime("%Y-%m-%d")
        if today not in self.daily_stats:
            self.daily_stats[today] = {"net_pnl": 0.0, "commissions": 0.0, "trades": 0}
        
        self.daily_stats[today]["net_pnl"] = round(self.daily_stats[today]["net_pnl"] + net_usd, 2)
        self.daily_stats[today]["commissions"] = round(self.daily_stats[today]["commissions"] + total_comm, 2)
        self.daily_stats[today]["trades"] += 1

        trade_log = {
            "pos_id": pos.id,
            "symbol": pos.symbol,
            "market": pos.market,
            "side": pos.side,
            "entry_price": pos.entry_price,
            "exit_price": curr_price,
            "quantity": pos.quantity,
            "gross_pnl": gross_pnl,
            "alpaca_commission": total_comm,
            "net_pnl": net_pnl,
            "reason": reason,
            "opened_at": pos.opened_at,
            "closed_at": datetime.now(TRT).strftime("%Y-%m-%d %H:%M:%S"),
            "trade_mode": settings.trading_mode,
            "is_shadow": pos.id.startswith("SHADOW"),
            "entry_estimated": bool(getattr(pos, "entry_estimated", False))
        }
        try:   # kaynak defteri yüklenemese bile kapanış (geçmiş/DB/save_state) yarıda kalmaz
            from services.engine.source_ledger import record_close as _rc
            _rc(pos, trade_log)
        except Exception:
            pass
        if pos.market == "CRYPTO" and not getattr(pos, "is_paper", False) and not pos.id.startswith("SHADOW"):
            self.recent_real_close[_base_of(pos.symbol)] = time.time()      # senkronun hayalet yeniden sahiplenmesini engeller
        self.trade_history.insert(0, trade_log)
        db_manager.insert_trade_history(trade_log)
        self.save_state()

        # Y2 DÜZELTİLDİ: Öğrenme döngüsü — kapanan pozisyon deneyim hafizasına kaydediliyor
        try:
            from services.engine.experience_memory_engine import experience_memory_engine
            # Rejim GİRİŞ/kapanış anındaki piyasa durumundan gelir; eskiden SONUÇTAN üretiliyordu ("GÜÇLÜ BOĞA" if net>0) ve
            # kümelere sonucu sızdırıyordu (kazanan her zaman 'boğa', kaybeden 'zarar rejimi' kümesine yazılıyordu).
            try:
                from services.engine.darwin_evolution_engine import DarwinEvolutionEngine as _DEE
                market_regime = str(getattr(_DEE, "_last_known_regime", "") or "BILINMIYOR")
            except Exception:
                market_regime = "BILINMIYOR"
            experience_memory_engine.record_completed_trade(
                symbol=pos.symbol,
                action=pos.side,
                entry_price=pos.entry_price,
                exit_price=curr_price,
                pnl_pct=round((net_pnl / (pos.entry_price * pos.quantity)) * 100.0, 2) if pos.entry_price * pos.quantity > 0 else 0.0,   # pay ile aynı para birimi (TRY pozisyonda nominal USD'dir)
                market_regime=market_regime,
                indicators={**(pos.entry_indicators or {}), "market": pos.market, "reason": reason, "is_shadow": pos.id.startswith("SHADOW"),
                            "source": trade_log.get("source")},
                ai_confidence=pos.confidence_score,
                pnl_amount=net_pnl,
                pnl_is_net=True,                      # net_pnl komisyon düşülmüş: ikinci kez düşülmez
                exit_reason=str(reason),
                duration_minutes=_shadow_age_min(pos),
            )
        except Exception as me:
            # (yerel yeniden-import kaldırıldı: modül düzeyindeki logger/settings kullanılır)
            logger.warning(f"[MEMORY WARN] Deneyim hafizası güncelleme hatası: {me}")

        # === DEVRE KESICI: Kapanan pozisyonun sonucunu kaydet ===
        try:
            from services.risk_engine.consecutive_loss_breaker import consecutive_loss_breaker
            try:
                from core.markets import get_profile as _gp
                _band = float(_gp(pos.market).round_trip_cost_pct) + 0.20   # maliyet + %0.20: bu bandın içindeki zarar yön hatası değil komisyondur
            except Exception:
                _band = 0.0
            _pct = (net_pnl / (pos.entry_price * pos.quantity) * 100.0) if pos.entry_price * pos.quantity > 0 else None
            consecutive_loss_breaker.record_trade_result(pos.symbol, net_pnl, pnl_pct=_pct, scratch_band_pct=_band)
        except Exception as clb_e:
            pass

        # === ML MODEL: Kapanan pozisyonun ozelliklerini egitim verisine ekle ===
        try:
            from services.trainer.ml_signal_predictor import ml_predictor
            indicators_at_close = {"market": pos.market, "reason": reason}
            ml_predictor.record_trade_result(
                symbol=pos.symbol,
                indicators=indicators_at_close,
                pnl=net_pnl,
                context={}
            )
        except Exception as ml_e:
            pass

        return trade_log

    def _autonomous_opportunity_hunter(self):
        """
        [DEVRE DIŞI] Bu motor auto_runner.py Hunter Mode v3 ile çakışıyordu.
        Otonom al-sat kararları artık yalnızca auto_runner.py tarafından verilir.
        live_stream.py sadece fiyat güncellemesi ve pozisyon yönetimi yapar.
        """
        return  # Çift motor çakışması giderildi — auto_runner.py tek avcı



    @staticmethod
    def _be_floor_of(pos, entry: float) -> float:
        """Başa-baş tabanı (%) pozisyon başına bir kez hesaplanır (eski +%2 kalkanının kuralı, artık R-birimli politikada)."""
        v = getattr(pos, "dx_be_min", None)
        if v is None:
            from services.risk_engine import dynamic_exit as DX
            v = DX.be_floor(pos.symbol, pos.market, entry, getattr(pos, "atr_value", 0.0))
            try:
                pos.dx_be_min = v
            except Exception:
                pass
        return float(v)

    @staticmethod
    def _legacy_trailing_active() -> bool:
        """Eski iz sürücü / sabit başa-baş zırhı yalnız canlı politika FIXED/TRAIL iken ya da dinamik çıkış kapalıyken çalışır."""
        from services.risk_engine import dynamic_exit as DX
        if not DX.ENABLED:
            return True
        try:
            from services.engine import learned_params as _lp
            policy = _lp.get("live_policy", "DYN_PLUS")
        except Exception:
            policy = "DYN_PLUS"
        return DX.POLICY_FEATURES.get(policy) is None

    def _twin_atr_pct(self, symbol: str) -> Optional[float]:
        """TRY çiftinin USDT ikizinin (OP_TRY -> OPUSDT) taze ATR yüzdesi; yoksa/bayatsa None (uydurulmaz)."""
        t = self.market_prices.get(_base_of(symbol) + "USDT") or {}
        try:
            a = float(t.get("atr_pct") or 0.0)
            fresh = time.time() - float(t.get("last_updated_ts") or 0.0) < 600.0
        except (TypeError, ValueError):
            return None
        return a if (a > 0 and fresh) else None

    def _dynamic_exit_step(self, pos, curr_price: float, search_sym: str) -> None:
        """LONG pozisyon için dinamik SL/TP adımı (saf kural: services/risk_engine/dynamic_exit.py). SL yalnız sıkılaşır."""
        from services.risk_engine import dynamic_exit as DX
        if not DX.ENABLED or pos.side != "BUY":
            return
        if _is_real_pos(pos):                              # menzil stopu politika seçiminden bağımsız (FIXED/TRAIL'de de)
            now = time.time()
            try:
                from services.engine.behavior_atlas import behavior_atlas as _ba
                _rr = range_reset(pos, curr_price, _ba.ranges(pos.symbol), now)
            except Exception as _re:
                _rr = None
                logger.debug(f"[MENZİL STOPU] {pos.symbol}: {_re}")
            if _rr and _rr.get("changed"):
                logger.warning(f"📏 [MENZİL STOPU] {pos.symbol} (gerçek): SL {_rr['old_sl']} -> {pos.stop_loss_price} | TP {_rr['old_tp']} -> "
                               f"{pos.target_profit_price} (varlığın aralığı: SL %{_rr['sl_pct']}, TP %{_rr['tp_pct']}; kâr kilidi {'var' if _rr['locked'] else 'yok'})")
                log = list(getattr(pos, "dx_log", []) or [])[-19:]
                log.append({"ts": round(now), "rules": ["RANGE_RESET"], "sl": [_rr["old_sl"], pos.stop_loss_price],
                            "tp": [_rr["old_tp"], pos.target_profit_price]})
                pos.dx_log = log
                try:
                    self.save_state()
                except Exception:
                    pass
            # GÜVENLİK ZAMAN STOPU (gerçek TR): tez 72 sa içinde işlemediyse sermaye ölü beklemesin. Satış close_position yolundan geçer
            # (yedek borsa stopu önce kaldırılır). Denemeler 5 dk arayla; kapatma başarısızsa her tikte tekrar satış emri gitmez.
            try:
                _ts_reason = real_time_stop_reason(pos, curr_price, _shadow_age_min(pos), float(getattr(settings, "tr_time_stop_hours", 0) or 0))
            except Exception:
                _ts_reason = None
            if _ts_reason and now - float(getattr(pos, "time_stop_try_ts", 0.0) or 0.0) > 300.0:
                pos.time_stop_try_ts = now
                logger.warning(f"⏳ [TR ZAMAN STOPU] {pos.symbol} (gerçek): {_ts_reason} -> kapatılıyor")
                self.close_position(pos.id, "CLOSED_TIME_STOP_TR")
                return
        # Canlı çıkış politikasını öğrenme yöneticisi arena yarışının sonucuna göre OTOMATİK seçer (varsayılan DYN_PLUS).
        try:
            from services.engine import learned_params as _lp
            policy = _lp.get("live_policy", "DYN_PLUS")
        except Exception:
            policy = "DYN_PLUS"
        feats = DX.POLICY_FEATURES.get(policy)
        if feats is None:                                   # FIXED / TRAIL: dinamik adım yok (eski iz sürücü/başa-baş kodu çalışmaya devam eder)
            return
        now = time.time()
        if now - float(getattr(pos, "dx_last_ts", 0.0) or 0.0) < 15.0:
            return
        pos.dx_last_ts = now
        e = float(pos.entry_price)
        if not getattr(pos, "dx_init_tp", None):          # önceden açılmış pozisyon: ilk görülen seviyeler başlangıç sayılır
            pos.dx_init_tp = pos.target_profit_price
            pos.dx_init_sl = pos.stop_loss_price if pos.stop_loss_price < e * 0.995 else e * 0.98
        ctx = DX.tick_context(pos.symbol, self.market_prices.get(search_sym))
        # TRY çiftlerinde (OP_TRY, POL_TRY…) TradingView ATR'si yok: atr_value=0 iken iz sürücü/dinamik çıkış oynaklığı bilmeden yedek
        # mesafeye düşüyordu. Aynı varlığın USDT ikizinin canlı ATR YÜZDESİ kullanılır (yüzde ölçekte para birimi fark etmez).
        _tw = self._twin_atr_pct(pos.symbol) if "TRY" in str(pos.symbol).upper() else None
        if ctx.get("atr_pct_now") is None and _tw:
            ctx["atr_pct_now"] = _tw
        if _tw and not getattr(pos, "dx_atr_entry_pct", None) and not float(getattr(pos, "atr_value", 0.0) or 0.0):
            pos.dx_atr_entry_pct = round(_tw, 4)
            pos.atr_value = round(e * _tw / 100.0, 8)
            logger.info(f"📐 [İKİZ ATR] {pos.symbol}: USDT ikizinden ATR %{_tw:.2f} -> {pos.atr_value} (TRY ölçeği); iz sürücü artık oynaklığa göre.")
        if not getattr(pos, "dx_entry_tape", None):
            pos.dx_entry_tape = ctx["tape_now"] or "UNKNOWN"
        if getattr(pos, "dx_entry_tier", None) is None:
            try:
                from services.engine.rank_bridge import get_row as _gr2
                pos.dx_entry_tier = int((_gr2(pos.symbol, max_age=300.0) or {}).get("tier") or 0)
            except Exception:
                pos.dx_entry_tier = 0
        try:
            op = datetime.fromisoformat(str(pos.opened_at))
            if op.tzinfo is None:
                op = op.replace(tzinfo=TRT)
            elapsed = max(0.0, (datetime.now(timezone.utc) - op).total_seconds() / 60.0)
        except Exception:
            elapsed = 0.0
        atr_e = getattr(pos, "dx_atr_entry_pct", None)
        if not atr_e and getattr(pos, "atr_value", 0.0):
            atr_e = float(pos.atr_value) / e * 100.0
        try:
            from core.markets import get_profile
            cost = float(get_profile(pos.market).round_trip_cost_pct)
        except Exception:
            cost = 0.4
        _real = _is_real_pos(pos)
        res = DX.manage(entry=e, price=curr_price, peak=max(pos.highest_price_seen, curr_price), sl=pos.stop_loss_price,
                        tp=pos.target_profit_price, init_tp=float(pos.dx_init_tp), init_sl=float(pos.dx_init_sl), elapsed_min=elapsed,
                        max_hold_min=float(getattr(pos, "dx_hold", None) or DX.DEFAULT_HOLD_MIN.get(pos.market, 240.0)),
                        atr_pct_now=ctx["atr_pct_now"], atr_pct_entry=atr_e, tape_now=ctx["tape_now"],
                        tape_entry=getattr(pos, "dx_entry_tape", None), cost_pct=cost, partial_taken=pos.partial_profit_taken,
                        giveback=feats["giveback"], fuse=bool(feats["fuse"] and int(getattr(pos, "dx_entry_tier", 0) or 0) >= DX.FUSE_MIN_TIER),
                        macro_level=DX.macro_level() if feats["macro"] else 0,
                        be_min_pct=LiveTradeManager._be_floor_of(pos, e), time_rules=not _real)
        pos.dx_p, pos.dx_t = res["progress"], res["time_frac"]        # fırsat-maliyeti rotasyonu 'durağan mı' kararı için
        # KADEME: +1R'de pozisyonun 1/3'ü satılır; kalan TP'de moonbag (%50) + iz sürücüyle koşar. partial bayrağı geri açılır ki moonbag çalışsın.
        if feats["ladder"] and not TP1_FRAC and not getattr(pos, "dx_rung", False) and not pos.partial_profit_taken \
                and now - float(getattr(pos, "dx_rung_try_ts", 0.0) or 0.0) > 300.0:
            f = DX.ladder_due(e, float(pos.dx_init_sl), curr_price, False, feats.get("ladder_frac", DX.LADDER_FRAC))
            if f > 0:
                pos.dx_rung_try_ts = now
                q0 = pos.quantity
                self._take_partial_profit(pos.id, ratio=f)
                if pos.quantity < q0:
                    pos.partial_profit_taken = False
                    pos._is_partial_locked = False
                    pos.dx_rung = True
                    logger.info(f"🪜 [KADEME] {pos.symbol} +1R: pozisyonun %{int(f * 100)}'i satıldı; kalanı moonbag/iz sürücü ile koşuyor.")
        if not (res["sl_changed"] or res["tp_changed"]):
            return
        old_sl, old_tp = pos.stop_loss_price, pos.target_profit_price
        if res["sl_changed"]:
            pos.stop_loss_price = round(res["sl"], 8)
            if pos.stop_loss_price >= e:                    # kâr kilidi: iz sürücü gibi davranır (anında kes, iğne kalkanı yok)
                pos.trailing_stop_activated = True
        if res["tp_changed"]:
            pos.target_profit_price = round(res["tp"], 8)
        pos.dx_n = int(getattr(pos, "dx_n", 0) or 0) + 1
        log = list(getattr(pos, "dx_log", []) or [])[-19:]
        log.append({"ts": round(now), "rules": res["rules"], "sl": [old_sl, pos.stop_loss_price], "tp": [old_tp, pos.target_profit_price],
                    "p": res["progress"], "t": res["time_frac"]})
        pos.dx_log = log
        logger.info(f"🧭 [DİNAMİK ÇIKIŞ] {pos.symbol} {','.join(res['rules'])}: SL {old_sl}->{pos.stop_loss_price} | TP {old_tp}->{pos.target_profit_price} "
                    f"(ilerleme {res['progress']}, süre {res['time_frac']})")
        try:
            from services.broker.factory import get_broker
            b_name = "BINANCE" if pos.market == "CRYPTO" else "ALPACA"
            if not _sim_crypto(pos):
                get_broker(b_name).update_bracket_orders(pos.symbol, take_profit_price=pos.target_profit_price, stop_loss_price=pos.stop_loss_price)
        except Exception as _be:
            logger.debug(f"[DYNAMIC EXIT BRACKET] {_be}")

    def _evaluate_open_positions(self):
        self.sync_with_db()
        
        # === MAKSİMUM GÜNLÜK ZARAR (DAILY DRAWDOWN) KİLL-SWITCH ===
        # Otonom bot tam kapasite çalışır. Pozisyonların SL, TP, Trailing Stop ve Zaman Aşımı
        # değerlendirmeleri kesintisiz devam eder.
        
        for pos_id, pos in list(self.positions.items()):
            if pos.status != "OPEN":
                continue
            if getattr(pos, "user_managed", False):
                continue                                  # KULLANICI YÖNETİMİNDE (borsada kendi emri): bot SL/TP/kısmi/zaman çıkışı uygulamaz

            # DOKTRİN REFORMU: 6 saat gibi rastgele süre kısıtlarıyla kârdaki veya sağlıklı pozisyonları
            # alakasız şekilde kapatma (CLOSED_MAX_6H_TIMEOUT) iptal edildi.
            # Pozisyon hedefine (TP) veya izleyen stopuna (Trailing Stop) sadık kalır.

            # Hayalet Senkronizasyon (Ghost Position Loop) Koruması:
            # Piyasa kapalıyken yerel Stop Loss / Take Profit değerlendirmesi yapma.
            # Alpaca kapalı piyasada emri beklemeye alır, ancak yerel motor pozisyonu
            # kapatıp ML'e "ZARAR REJİM" kaydeder. Sonra sync_with_broker çalışıp
            # kapanmamış Alpaca pozisyonunu geri getirir ve bu döngü ML veritabanını çöplüğe çevirir.
            is_open = True
            try:
                from services.risk_engine.market_hours import market_hours_validator
                is_open, _, _ = market_hours_validator.is_market_open(pos.symbol, for_exit=True)
            except Exception:
                pass

            search_sym = pos.symbol
            if search_sym not in self.market_prices and (search_sym + "T") in self.market_prices:
                search_sym = search_sym + "T"

            # Kripto Varlıklar İçin Canlı Borsa Ticker Beslemesi (Binance TR / Binance)
            if pos.market == "CRYPTO":
                mkt_data = self.market_prices.get(search_sym, {})
                ts = mkt_data.get("last_updated_ts", 0)
                if not mkt_data or (time.time() - ts) > 20:
                    try:
                        from services.broker.factory import get_broker
                        b_broker = get_broker("BINANCE")
                        if b_broker and hasattr(b_broker, "get_realtime_prices"):
                            rt_dict = b_broker.get_realtime_prices([pos.symbol])
                            p_info = rt_dict.get(pos.symbol) or rt_dict.get(pos.symbol.upper())
                            p_val = float(p_info.get("price", 0.0)) if isinstance(p_info, dict) else float(p_info or 0.0)
                            if p_val > 0:
                                # Mevcut kaydı (RSI/CMF/hacim/MTF/değişim) KORU; eskiden tüm kayıt yeniden yazılıp bu alanlar siliniyordu
                                # ve rejim ortalamasına change=0 / RSI=50 değerleri karışıyordu.
                                rec = dict(self.market_prices.get(pos.symbol) or {})
                                rec.update({
                                    "price": p_val,
                                    "high": max(float(rec.get("high") or 0.0), p_val),
                                    "low": min(float(rec.get("low") or p_val), p_val),
                                    "market": rec.get("market") or getattr(pos, "market", "CRYPTO"),
                                    "last_updated_ts": time.time(),
                                    "source": "BINANCE_LIVE"
                                })
                                rec.setdefault("change_pct", 0.0)
                                self.market_prices[pos.symbol] = rec
                                search_sym = pos.symbol
                    except Exception:
                        pass

            curr_price = self.market_prices.get(search_sym, {}).get("price", pos.current_price)
            last_ts = self.market_prices.get(search_sym, {}).get("last_updated_ts", None)

            # Fail-closed: timestamp yoksa veya fiyat 90 saniyeyi geçtiyse
            # statik veriye dayanarak yerel stop/TP kapatması yapma.
            if last_ts is None:
                logger.debug(f"[NO TIMESTAMP] {pos.symbol} için taze fiyat zamanı yok — değerlendirme atlandı.")
                continue
            if (time.time() - last_ts) > 90:
                logger.debug(f"[STALE PRICE] {pos.symbol} fiyat verisi eskidi ({int(time.time()-last_ts)}s) — değerlendirme atlandı.")
                continue

            # API Hatalarına Karşı Güvenlik Kalkanı: Fiyat 0 veya negatifse işlem yapma!
            if curr_price <= 0.0:
                continue

            # Her zaman yerel fiyatı güncelle (Kripto için zorunludur çünkü Alpaca Sync Kripto verisini beslemez)
            pos.current_price = curr_price

            if pos.side == "BUY":
                # En yüksek fiyat güncellemesi (Trailing Stop İçin)
                if curr_price > pos.highest_price_seen:
                    pos.highest_price_seen = curr_price

                gross = (curr_price - pos.entry_price) * pos.quantity
                pct = ((curr_price - pos.entry_price) / pos.entry_price) * 100.0
                
                # Arayüz (Dashboard) Dinamikliği İçin PnL'i Anlık Güncelle
                pos.unrealized_pnl = gross
                pos.unrealized_pnl_pct = pct

                # === KURUMLARIN GEMİYİ TERK ETMESİ (SMART MONEY DUMP / INSTITUTIONAL EXIT) ===
                # KAPSAM: yalnız otonom KÂĞIT defter. Gerçek TR / elle alınan pozisyonu kâr-zarara bakmadan kapatmak 'alakasız satış
                # yasak' doktrinine aykırıydı (SL/TP dışı çıkış); gerçek pozisyonda koruma stop ve yedek borsa stopudur.
                cmf = self.market_prices.get(search_sym, {}).get("cmf")
                if cmf is not None and float(cmf) <= -0.15 and _time_stop_eligible(pos):
                    if is_open:
                        logger.warning(f"🚨 [SMART MONEY DUMP] {pos.symbol} için CMF {float(cmf):.3f} seviyesine çakıldı! Kurumlar boşaltıyor. Kâr/Zarar: %{pct:.2f}. ACİL ÇIKIŞ (Kaos öncesi kaçış).")
                        from services.engine.bot_thought_stream import bot_thought_stream
                        bot_thought_stream.add("🌊 SMART MONEY SÖRFÜ", pos.symbol, f"Kurumlar gemiyi terk ediyor (CMF: {float(cmf):.2f}). Biz de iniyoruz.", "WARNING")
                        self.close_position(pos_id, "CLOSED_SMART_MONEY_DUMP")
                        continue

                # === OTONOM KONSEY & VARLIK ZEKASI: ACİL SİSTEMİK ÇÖKÜŞ (FLASH CRASH) DENETİMİ ===
                # DOKTRİN REFORMU: -%2.5 gibi sıradan gün içi çekilmelerde acil stop tetiklemek
                # otonom zekanın dinamik elastik SL/TP kararlarını sabote ediyordu.
                # Yalnızca ani ve felaket düzeyindeki (% -12.0 altı) sistemik çökmelerde devreye girer.
                # Tüm olağan stop-loss ve kâr kararları Konsey'in dinamik SL'ine (pos.stop_loss_price) ve Kauçuk Kalkan'a aittir.
                systemic_crash_limit = -12.0 if pos.market == "CRYPTO" else -8.0
                if pct <= systemic_crash_limit and not pos.trailing_stop_activated:
                    if is_open:
                        logger.warning(f"🚨 [GERÇEK FLASH CRASH] {pos.symbol} %{pct:.2f} felaket düşüşü! Acil sistemik devre kesici tetikleniyor.")
                        self.close_position(pos_id, "CLOSED_FLASH_CRASH")
                        continue

                # === ⚡ HACİM ÇEKİLMESİ & DİRENÇ REDDİ ERKEN TAHLİYE SENSÖRÜ (VOLUME FADE EJECT) ===
                # Dashboard Hatası Çözümü: 12 Hacim Çekilmesi ve 10 Direnç Reddi olayını erkenden yakalar.
                # Eğer pozisyon >= 15 dakikadır açıksa, fiyat dirençte patinaj çekiyorsa (-0.8% <= pct <= +0.35%)
                # ve hacim tabana vurduysa (vol_ratio < 0.45) ve para çıkışı varsa: Sert stop beklemeden başa başa yakın kaç!
                # KAPSAM: yalnız otonom KÂĞIT defter (_time_stop_eligible). Blok eskiden tarih ayrıştırma hatasıyla hiç çalışmıyordu (verisi yok);
                # 'hacim kuruması yüzünden satış yasak' doktrini nedeniyle gerçek TR / elle alınan / gölge pozisyonlara UYGULANMAZ. Sonuç
                # kapanış nedeni CLOSED_VOLUME_FADE ile ölçülür; kanıt (n>=30, net) yoksa kapatılmalı.
                try:
                    if pos.opened_at and settings.trading_mode == "PAPER" and _time_stop_eligible(pos):
                        elapsed_sec = _shadow_age_min(pos) * 60.0
                        if elapsed_sec >= 900:  # En az 15 dakika geçti
                            live_mkt = self.market_prices.get(search_sym, {})
                            cur_vol = float(live_mkt.get("volume_ratio") or live_mkt.get("vol_ratio") or 1.0)
                            cur_cmf = float(live_mkt.get("cmf") or 0.0)
                            cur_xr = float(live_mkt.get("xray_ratio") or live_mkt.get("xray") or 1.0)
                            if -0.85 <= pct <= 0.35 and cur_vol <= 0.45 and (cur_cmf < -0.05 or cur_xr < 0.95):
                                if is_open:
                                    logger.warning(f"⚡ [VOLUME FADE EJECT] {pos.symbol} 15dk sonra hacim kurudu (Vol:{cur_vol:.2f}x, CMF:{cur_cmf:.2f}, XR:{cur_xr:.2f}). Dirençten tokat yemeden erken tahliye! PnL: %{pct:.2f}")
                                    from services.engine.bot_thought_stream import bot_thought_stream
                                    bot_thought_stream.add("⚡ HACİM ÇEKİLMESİ TAHLİYESİ", pos.symbol, f"Hacim çekildi ve tahta dirençte patinaj yapıyor. Sert stop yemeden erken tahliye yapıldı (%{pct:.2f}).", "WARNING")
                                    self.close_position(pos_id, "CLOSED_VOLUME_FADE")
                                    continue
                except Exception as _vf_err:
                    pass

                # === HOPIUM / DERİN ZARAR KES (REALLOCATION) ===
                try:
                    from services.engine.risk_engine import RiskEngine
                    if RiskEngine.evaluate_portfolio_reallocation(pos.entry_price, curr_price, max_drawdown_pct=0.15) == "REALLOCATE":
                        if is_open:
                            logger.error(f"💥 [HOPIUM KIRICI - REALLOCATE] {pos.symbol} ağır zararda (%{pct:.2f}). Sistem ACTIVE_TRAILING felcinden kurtulmak için işlemi acil kesiyor!")
                            self.close_position(pos_id, "CLOSED_REALLOCATE")
                            continue
                except Exception as e:
                    pass

                # DOKTRİN REFORMU: 5 dakikalık gürültülü barlarda erken panik satışı (CLOSED_EARLY_PANIC_STOP)
                # veya sağlıklı dinlenmelerde hacim kuruması (CLOSED_VOLUME_EXHAUSTION) yüzünden
                # alakasız satış yapılması KESİNLİKLE YASAKLANDI.
                # Balinaların %5.68 iğne attığı piyasada -%0.8'de panik satışı yapmak balinanın kucağına mal bırakmaktır.
                # Kârı Dinamik Trailing Stop korur, riski Yapısal Stop-Loss (pos.stop_loss_price) keser.

                # AKILLI ÇIKIŞ (Erken Kâr Alma)
                # Eğer pozisyon %1.5'tan fazla kârdaysa ve momentum zayıflıyorsa (RSI aşırı şişmiş vs. veya hacim düştüyse)
                # Otonom Tarayıcı RSI verisine doğrudan erişemediğimizden fiyatın tepeden %1 düşüşüne de bakabiliriz.
                
                # İZLEYEN STOP (Rejim Matrisi - Dinamik Step-Up Trailing Stop)
                # TEK KURAL SETİ: canlı çıkış politikası DYN / DYN_PLUS / DYN_HALF iken bu eski rejim-yüzdeli iz sürücü ve aşağıdaki
                # sabit +%2 başa-baş zırhı ÇALIŞMAZ: SL yalnız sıkılaştığı için arenada ölçülmüş R-birimli politikayı (1b) eziyordu.
                # Yalnız FIXED/TRAIL politikasında ya da dinamik çıkış kapalıyken eski yol işler.
                _legacy_trail = self._legacy_trailing_active()
                # Risk Modu x Piyasa Rejimi kombinasyonundan makas mesafesi alınır.
                try:
                    from services.engine.market_regime_engine import regime_engine as _re_engine
                    trailing_dist_raw = _re_engine.get_trailing_dist(
                        risk_mode=settings.current_risk_mode,
                        market=pos.market,
                        pct_gain=pct
                    )
                except Exception:
                    trailing_dist_raw = None

                if _legacy_trail and trailing_dist_raw is not None:
                    trailing_dist = 1.0 - trailing_dist_raw  # dist=0.05 -> 1.0-0.05=0.95

                    # OTONOM VARLIK ZEKASI & BİREYSEL KORUMA PROFİLİ (Asset Intelligence Engine)
                    # KULLANICI DİREKTİFİ: NEAR ve Kripto varlıklar en az +%2.0 kâra ulaşmadan başa-baş ALINMAZ!
                    from services.risk_engine.asset_intelligence import asset_intelligence_engine
                    ai_prof = asset_intelligence_engine.get_asset_profile(
                        symbol=pos.symbol,
                        market=pos.market,
                        entry_price=pos.entry_price,
                        atr_value=getattr(pos, 'atr_value', 0.0)
                    )

                    # Trailing Stop: Sadece varlık profiline göre belirlenen güvenli kâr eşiğinde aktive olur
                    # (Kripto için min +%3.5 kâr, hisseler için min +%2.0 kâr). Erken aktive edilip daraltılmaz!
                    if pct >= ai_prof.trailing_activation_pct:
                        pos.trailing_stop_activated = True
                        new_sl = round(pos.highest_price_seen * trailing_dist, 8)
                        if new_sl > pos.stop_loss_price:
                            old_sl = pos.stop_loss_price
                            pos.stop_loss_price = new_sl
                            logger.info(f"🤖 [AI-TRAILING v2] {pos.symbol} Dinamik Trailing SL güncellendi: {old_sl} -> {new_sl} (Kâr: %{pct:.2f}, Zirve: {pos.highest_price_seen})")

                        try:
                            from services.broker.factory import get_broker
                            b_name = "BINANCE" if pos.market == "CRYPTO" else "ALPACA"
                            broker = get_broker(b_name)
                            if not _sim_crypto(pos):
                                broker.update_bracket_orders(pos.symbol, take_profit_price=pos.target_profit_price, stop_loss_price=new_sl)
                        except Exception as e:
                            logger.error(f"[BRACKET UPDATE ERROR] {e}")

                # 1. AI-GÖLGE İZ SÜRÜM & OTONOM BAŞA-BAŞ ZIRHI (Break-Even Shield)
                # KULLANICI KESİN EMRİ: NEAR ve Kripto varlıklarda +%2.0 kâr görmeden ASLA başa-baş alınmaz!
                from services.risk_engine.asset_intelligence import asset_intelligence_engine
                ai_prof = asset_intelligence_engine.get_asset_profile(
                    symbol=pos.symbol,
                    market=pos.market,
                    entry_price=pos.entry_price,
                    atr_value=getattr(pos, 'atr_value', 0.0)
                )

                # Gerçek Başa-Baş Tetikleyicisi:
                # Kriptoda kesinlikle en az +%2.0 kâr eşiği aranır.
                base_be_trigger = ai_prof.be_trigger_price if ai_prof.be_trigger_price > 0 else (pos.entry_price * (1.0 + (ai_prof.min_be_profit_pct / 100.0)))
                actual_trigger_price = max(pos.break_even_trigger_price, base_be_trigger) if pos.break_even_trigger_price > 0 else base_be_trigger

                if _legacy_trail and not pos.break_even_activated and curr_price >= actual_trigger_price:
                    pos.break_even_activated = True
                    safe_sl = ai_prof.safe_be_stop_price if ai_prof.safe_be_stop_price > 0 else round(pos.entry_price * (1.0 + (ai_prof.safe_be_buffer_pct / 100.0)), 8)
                    if safe_sl > pos.stop_loss_price:
                        old_sl = pos.stop_loss_price
                        pos.stop_loss_price = safe_sl
                        logger.info(f"🛡️ [AI-SHADOW-SHIELD] {pos.symbol} +%{ai_prof.min_be_profit_pct:.2f} kâr eşiğini ({actual_trigger_price}) geçti! Başa-baş zırhı kilitlendi (Risk-Free): SL {old_sl} -> {pos.stop_loss_price}")
                        try:
                            from services.broker.factory import get_broker
                            b_name = "BINANCE" if pos.market == "CRYPTO" else "ALPACA"
                            broker = get_broker(b_name)
                            if not _sim_crypto(pos):
                                broker.update_bracket_orders(pos.symbol, take_profit_price=pos.target_profit_price, stop_loss_price=pos.stop_loss_price)
                        except Exception as e:
                            logger.error(f"[BRACKET UPDATE ERROR] {e}")

                # 1b. DİNAMİK ÇIKIŞ: alındıktan sonra anlık koşullara (ilerleme, süre, oynaklık, piyasa yönü) göre SL sıkılaşır / TP uyarlanır
                try:
                    self._dynamic_exit_step(pos, curr_price, search_sym)
                except Exception as _dx_err:
                    logger.debug(f"[DYNAMIC EXIT] {pos.symbol}: {_dx_err}")

                # 2. TP KONTROLÜ VE MOONBAG STRATEJİSİ (Parçalı Kâr: %4 Hedefinde %50 Kâr Cebe, Kalan Breakeven ile Uzaya)
                if curr_price >= pos.target_profit_price:
                    if is_open:
                        if not pos.partial_profit_taken:
                            _f1 = float(getattr(pos, "tp1_frac", None) or TP1_FRAC or 0.5)
                            logger.info(f"🎯 [TP1] {pos.symbol} hedefe ({pos.target_profit_price}) ulaştı: pozisyonun %{_f1 * 100:.0f}'i satılıyor, "
                                        f"kalan %{(1 - _f1) * 100:.0f} iz sürücüyle koşacak.")
                            self._take_partial_profit(pos_id, ratio=float(getattr(pos, "tp1_frac", None) or TP1_FRAC))
                            # Kalan %50'yi uzaya bırak — YALNIZ kısmi satış GERÇEKLEŞTİYSE. (Eskiden sonuç kontrol edilmeden TP +%50'ye
                            # taşınıyordu: borsa satışı reddedince pozisyon tam miktarla, hedefsiz 'moonbag' moduna düşüyordu.)
                            if pos.partial_profit_taken:
                                pos.target_profit_price = round(pos.entry_price * 1.50, 8) # %50 daha yukarı
                            continue
                        else:
                            # Zaten partial aldıysa ve "uzay" TP'sine de çarptıysa komple kapat
                            self.close_position(pos_id, "CLOSED_TP")
                            continue

                # 3. SL / Trailing Stop Kontrolü (İĞNE TUZAĞI KESİCİSİ - 5 DAKİKA ZAMAN TEYİDİ)
                if curr_price <= pos.stop_loss_price:
                    if is_open:
                        # Eğer Trailing stop aktifse anında kes (Kâr kilidi patlamış demektir, acıma yok!)
                        if pos.trailing_stop_activated:
                            self.close_position(pos_id, "CLOSED_TRAILING")
                            continue
                            
                        # Eğer normal (ilk) SL ise, iğne tuzağı korumasına gir
                        now_ts = time.time()
                        sl_hit_marker = getattr(pos, 'sl_hit_timestamp', 0)
                        
                        # Acil Çıkış Kuralı: Gerçek Bir Çöküş (Flash Crash) mi?
                        # Kripto için SL'nin %1.5 altı, Hisseler için %1.0 altı "Kesin Çöküş" sayılır.
                        hard_sl_dist = 0.985 if pos.market == "CRYPTO" else 0.990
                        hard_sl_price = pos.stop_loss_price * hard_sl_dist
                        
                        if curr_price < hard_sl_price:
                            logger.warning(f"🛑 [HARD SL HIT / NÜKLEER ÇÖKÜŞ] {pos.symbol} Fiyat SL noktasının çok altında (Sıradan bir iğne değil, çöküş var). Süre beklenmeden acil çıkış!")
                            self.close_position(pos_id, "CLOSED_SL")
                            continue
                            
                        # İğne Filtresi: İlk sarktığında süreci başlat
                        if sl_hit_marker == 0:
                            pos.sl_hit_timestamp = now_ts
                            logger.info(f"⏳ [WICK-SHIELD] {pos.symbol} SL bölgesine iğne attı. Mum kapanış teyidi bekleniyor...")
                            continue
                            
                        # Zaman Kuralı: Kripto 3 dk (180s), Hisse 5 dk (300s) boyunca SL altında kalırsa mum gövdesiyle kırılmıştır, kes.
                        conf_time_limit = 180 if pos.market == "CRYPTO" else 300
                        if (now_ts - sl_hit_marker) > conf_time_limit:
                            logger.warning(f"🛑 [WICK-SHIELD CONFIRMED] {pos.symbol} {conf_time_limit}s boyunca SL altında kaldı (Mum Kapanış Teyidi Alındı). Kestirip atılıyor.")
                            self.close_position(pos_id, "CLOSED_SL")
                            continue
                else:
                    # Fiyat SL'nin üstüne toparlarsa sayacı sıfırla (İğne Tuzağı Başarıyla Atlatıldı)
                    if getattr(pos, 'sl_hit_timestamp', 0) != 0:
                        logger.info(f"🛡️ [KAUÇUK KALKAN] {pos.symbol} iğne tuzağını atlattı ve güvenli bölgeye döndü!")
                        pos.sl_hit_timestamp = 0

                # 4. TIME-STOP (ÖLÜ PARA) KESİCİSİ - YZ (AI) İNSİYATİFLİ
                # KULLANICI EMRİ: Sadece PAPER (Gölge Arena) veya SHADOW_OPEN iken çalışsın. LIVE (Gerçek) işlemlerde zaman aşımı ile kesmek yok.
                if is_open and pos.opened_at and settings.trading_mode == "PAPER" and _time_stop_eligible(pos):
                    try:
                        diff_hours = _shadow_age_min(pos) / 60.0   # opened_at ISO/UTC her iki biçimi okur
                        
                        # BÖLÜNMÜŞ ZEKA (SPLIT-BRAIN) ZAMAN AŞIMI
                        # KONSEY DÜZELTMESİ: Kripto 4h → 6h (erken çıkış önleme)
                        # DB analizi: Birikim fazındaki pozisyonlar 4 saate sığmıyor
                        # Grafik: 'Zaman Stopu' ~22 adet — ikinci büyük zarar kategorisi
                        time_limit = 6.0 if pos.market == "CRYPTO" else 2.5
                        
                        if diff_hours >= time_limit and not getattr(pos, 'time_stop_evaluated', False):
                            pos.time_stop_evaluated = True
                            if pct < 1.0: # %1 bile kâr vermediyse
                                ml_prob = 0.50
                                try:
                                    from services.trainer.ml_signal_predictor import ml_predictor
                                    prob = ml_predictor.predict(pos.symbol, pos.entry_indicators or {})[0]   # (olasılık, eylem, lot çarpanı)
                                    ml_prob = prob
                                except:
                                    pass
                                
                                if ml_prob >= 0.65:
                                    logger.info(f"⏳ [TIME-STOP UZATMASI] {pos.symbol} {time_limit} saattir yatayda (Kâr: %{pct:.2f}) ama Yapay Zeka (Win: %{ml_prob*100:.1f}) patlama bekliyor. Süre uzatıldı!")
                                else:
                                    logger.info(f"💀 [DEAD MONEY] {pos.symbol} {time_limit} saattir yatayda (Kâr: %{pct:.2f}) ve Yapay Zeka umutsuz (Win: %{ml_prob*100:.1f}). Ölü para kesicisi ipini çekiyor!")
                                    self.close_position(pos_id, "CLOSED_TIME_STOP")
                                    continue
                    except Exception as e:
                        pass
            else:
                # SHORT (Açığa Satış) için Trailing Stop
                if pos.highest_price_seen == 0.0 or curr_price < pos.highest_price_seen:
                    pos.highest_price_seen = curr_price

                gross = (pos.entry_price - curr_price) * pos.quantity
                pct = ((pos.entry_price - curr_price) / pos.entry_price) * 100.0

                # === HOPIUM / DERİN ZARAR KES (REALLOCATION) ===
                try:
                    from services.engine.risk_engine import RiskEngine
                    # For short, current_price > entry_price means drawdown. evaluate_portfolio_reallocation expects (entry, current) where current < entry is drawdown.
                    # We can reverse them or write custom logic.
                    drawdown = (curr_price - pos.entry_price) / pos.entry_price
                    if drawdown >= 0.15:
                        if is_open:
                            logger.error(f"💥 [HOPIUM KIRICI - REALLOCATE SHORT] {pos.symbol} ağır zararda (%{pct:.2f}). Sistem ACTIVE_TRAILING felcinden kurtulmak için işlemi acil kesiyor!")
                            self.close_position(pos_id, "CLOSED_REALLOCATE")
                            continue
                except Exception as e:
                    pass

                is_sniper = settings.current_risk_mode.upper() == "SNIPER"
                
                orig_sl_pct = (pos.stop_loss_price - pos.entry_price) / pos.entry_price if pos.stop_loss_price > pos.entry_price else 0.03
                base_dist = 1.0 + min(orig_sl_pct, 0.02 if is_sniper else 0.03)

                if pct > 4.0:
                    trailing_dist = 1.005 # %0.5 makas!
                elif pct > 2.0:
                    trailing_dist = 1.008 # %0.8 makas!
                elif pct > 1.0:
                    trailing_dist = 1.012 # %1.2 makas!
                elif pct > 0.5:
                    trailing_dist = 1.015 # %1.5 makas
                else:
                    trailing_dist = base_dist

                pos.trailing_stop_activated = True
                new_sl = round(pos.highest_price_seen * trailing_dist, 8)
                if new_sl < pos.stop_loss_price:
                    old_sl = pos.stop_loss_price
                    pos.stop_loss_price = new_sl
                    logger.info(f"🤖 [AI-TRAILING SHORT] {pos.symbol} için İzleyen Stop daraltıldı! Eski: ${old_sl} -> Yeni: ${new_sl}")
                    try:
                        from services.broker.factory import get_broker
                        b_name = "BINANCE" if pos.market == "CRYPTO" else "ALPACA"
                        broker = get_broker(b_name)
                        if not _sim_crypto(pos):
                            broker.update_bracket_orders(pos.symbol, take_profit_price=pos.target_profit_price, stop_loss_price=new_sl)
                    except Exception as e:
                        logger.error(f"[BRACKET UPDATE ERROR] {e}")

                # 1. AI-GÖLGE İZ SÜRÜM SHORT (Başa Baş ve Erken Kâr Koruması)
                atr_pct = (pos.atr_value / pos.entry_price) * 100.0 if getattr(pos, 'atr_value', 0) > 0 and pos.entry_price > 0 else 0.0
                
                if atr_pct > 0:
                    early_protect_pct = max(0.4, min(atr_pct * 0.5, 2.5))
                else:
                    early_protect_pct = 1.0 if pos.market == "CRYPTO" else 0.6
                
                trigger_price_by_pct = pos.entry_price * (1 - (early_protect_pct / 100.0))
                actual_trigger_price = max(pos.break_even_trigger_price, trigger_price_by_pct) if pos.break_even_trigger_price > 0 else trigger_price_by_pct
                
                if not pos.break_even_activated and curr_price <= actual_trigger_price:
                    pos.break_even_activated = True
                    if pos.entry_price * 0.998 < pos.stop_loss_price:
                        old_sl = pos.stop_loss_price
                        pos.stop_loss_price = round(pos.entry_price * 0.998, 8)
                        logger.info(f"🛡️ [AI-RISK SHORT] {pos.symbol} kâra geçti. Başabaş noktasına çekildi: ${old_sl} -> ${pos.stop_loss_price}")
                        try:
                            from services.broker.factory import get_broker
                            b_name = "BINANCE" if pos.market == "CRYPTO" else "ALPACA"
                            broker = get_broker(b_name)
                            if not _sim_crypto(pos):
                                broker.update_bracket_orders(pos.symbol, take_profit_price=pos.target_profit_price, stop_loss_price=pos.stop_loss_price)
                        except Exception as e:
                            logger.error(f"[BRACKET UPDATE ERROR] {e}")

                # 2. TP KONTROLÜ VE MOONBAG STRATEJİSİ (Parçalı Kâr)
                if curr_price <= pos.target_profit_price:
                    if is_open:
                        if not pos.partial_profit_taken:
                            logger.info(f"🚀 [MOONBAG SHORT] {pos.symbol} Ana hedefe (TP: ${pos.target_profit_price}) ulaştı! %60 Kâr cebe atılıyor (Golden Lock), kalanı iz sürücüye bırakılıyor.")
                            self._take_partial_profit(pos_id, ratio=0.60)
                            pos.target_profit_price = round(pos.entry_price * 0.40, 8) # %60 daha aşağı
                            continue
                        else:
                            self.close_position(pos_id, "CLOSED_TP")
                            continue

                if curr_price >= pos.stop_loss_price:
                    if is_open:
                        reason = "CLOSED_TRAILING" if pos.trailing_stop_activated else "CLOSED_SL"
                        self.close_position(pos_id, reason)
                        continue

                # 4. TIME-STOP (ÖLÜ PARA) KESİCİSİ - YZ (AI) İNSİYATİFLİ
                # KULLANICI EMRİ: Sadece PAPER (Gölge Arena) veya SHADOW_OPEN iken çalışsın. LIVE (Gerçek) işlemlerde zaman aşımı ile kesmek yok.
                if is_open and pos.opened_at and settings.trading_mode == "PAPER" and _time_stop_eligible(pos):
                    try:
                        diff_hours = _shadow_age_min(pos) / 60.0   # opened_at ISO/UTC her iki biçimi okur
                        
                        # BÖLÜNMÜŞ ZEKA (SPLIT-BRAIN) ZAMAN AŞIMI: Kripto 4 Saat, NASDAQ/BIST 2 Saat
                        time_limit = 4.0 if pos.market == "CRYPTO" else 2.0
                        
                        if diff_hours >= time_limit and not getattr(pos, 'time_stop_evaluated', False):
                            pos.time_stop_evaluated = True
                            if pct < 1.0:
                                ml_prob = 0.50
                                try:
                                    from services.trainer.ml_signal_predictor import ml_predictor
                                    prob = ml_predictor.predict(pos.symbol, pos.entry_indicators or {})[0]   # (olasılık, eylem, lot çarpanı)
                                    ml_prob = prob
                                except:
                                    pass
                                
                                if ml_prob >= 0.65:
                                    logger.info(f"⏳ [TIME-STOP UZATMASI SHORT] {pos.symbol} {time_limit} saattir yatayda (Kâr: %{pct:.2f}) ama Yapay Zeka patlama bekliyor. Süre uzatıldı!")
                                else:
                                    logger.info(f"💀 [DEAD MONEY SHORT] {pos.symbol} {time_limit} saattir yatayda (Kâr: %{pct:.2f}) ve Yapay Zeka umutsuz. İpi çekiliyor!")
                                    self.close_position(pos_id, "CLOSED_TIME_STOP")
                                    continue
                    except Exception as e:
                        pass

            # CANLI KOKPİT GERÇEK ZAMANLI PNL HESABI (Tüm Modlar İçin)
            # Kullanıcı talebi: Gerçek al-sat için komisyon totalden çıkarılsın, simülasyon hesaplanmasın.
            is_sim = settings.trading_mode == "SIMULATION" or pos.status == "SHADOW_OPEN"
            est_comm = 0.0
            if not is_sim:
                comm_details = self.calculate_alpaca_commission(pos.symbol, pos.market, pos.entry_price, curr_price, pos.quantity, pos.entry_price * pos.quantity)
                est_comm = comm_details["total_commission"]
            
            pos.commission_fees = est_comm
            pos.unrealized_pnl = round(gross - est_comm, 2)
            # Taban pozisyonla AYNI para biriminde: elle sahiplenilen X_TRY'de nominal_value USD'dir, K/Z TRY -> yüzde ~USDTRY kat şişiyordu
            _base = pos.entry_price * pos.quantity
            pos.unrealized_pnl_pct = round((pos.unrealized_pnl / _base) * 100.0, 2) if _base > 0 else 0.0

live_trade_manager = LiveTradeManager()
