import asyncio
import time
from core.logger import logger
from core.config import settings


class WickShield:
    """
    5 Dakikalık Mum Kapanış / Fitil Koruması (Wick-Shield).
    Piyasa yapıcıların ve balinaların attığı anlık silkeleme iğnelerine (stop-hunt / fake wick)
    karşı korur. Fiyat stop-loss çizgisini ihlal ettiğinde hemen piyasa emriyle
    pozisyonu kapatmaz; 5 dakika (300 saniye) boyunca teyit bekler.
    
    - Eğer fiyat 5 dakika içinde tekrar SL seviyesinin üstüne toparlarsa (fitil/silkeleme):
      Sayaç sıfırlanır, tuzak başarıyla atlatılmış sayılır.
    - Eğer Nükleer Çöküş (Hard Crash) varsa (SL'nin %3.0 daha altına sert sarkarsa):
      Süre beklenmeden sermayeyi kurtarmak için acil çıkış tetiklenir.
    - Eğer 5 dakika boyunca SL altında kalmaya devam ederse:
      Mum gövdesiyle kırılım teyit edilmiş sayılır ve stop tetiklenir.
    """
    def __init__(self, confirmation_window_sec: int = 300):
        self.confirmation_window_sec = confirmation_window_sec  # 5 dk (300 sn)
        self.breach_timestamps = {}  # pos_id -> timestamp

    def evaluate_sl_breach(self, pos_id: str, symbol: str, current_price: float, sl_price: float, is_crypto: bool = True) -> tuple:
        """
        Döner: (should_exit: bool, reason: str, remaining_sec: float)
        """
        now = time.time()
        if sl_price <= 0:
            return False, "Geçersiz SL", 0.0

        # Hard Crash Koruması: Fiyat SL'nin %3.0 altına indiyse fitil değil gerçek çöküştür
        crash_dist = 0.970 if is_crypto else 0.985
        hard_sl_price = sl_price * crash_dist
        if current_price < hard_sl_price:
            self.breach_timestamps.pop(pos_id, None)
            return True, "NÜKLEER ÇÖKÜŞ (Hard Crash - SL %3.0 aşıldı)", 0.0

        # İlk ihlal anı
        if pos_id not in self.breach_timestamps:
            self.breach_timestamps[pos_id] = now
            logger.info(f"🛡️ [WICK-SHIELD AKTİF] {symbol} SL ({sl_price:.4f}) altına sarktı (Fiyat: {current_price:.4f}). 5 Dakikalık Fitil Koruması başladı!")
            return False, "İğne Filtresi devrede (Teyit bekleniyor)", self.confirmation_window_sec

        elapsed = now - self.breach_timestamps[pos_id]
        remaining = max(0.0, self.confirmation_window_sec - elapsed)

        if elapsed >= self.confirmation_window_sec:
            self.breach_timestamps.pop(pos_id, None)
            return True, f"5 Dakika Mum Kapanış Teyidi Alındı ({int(elapsed)}s)", 0.0

        return False, f"İğne Koruması ({int(remaining)}s kaldı)", remaining

    def reset_breach(self, pos_id: str, symbol: str = ""):
        if pos_id in self.breach_timestamps:
            self.breach_timestamps.pop(pos_id, None)
            logger.info(f"💎 [WICK-SHIELD BAŞARILI] {symbol} SL seviyesinin üstüne toparladı! Balina silkelemesi başarıyla atlatıldı.")


wick_shield = WickShield(confirmation_window_sec=300)


def calculate_atr_based_tp_sl(
    entry_price: float,
    atr_value: float = 0.0,
    atr_pct: float = None,
    side: str = "BUY",
    is_crypto: bool = False,
    risk_mode: str = "AGGRESSIVE",
    regime: str = "SIDEWAYS",
    symbol: str = "UNKNOWN",
    volume_spike: float = 1.0,
    is_breakout: bool = False,
    depth_ratio: float = 1.0,
    spread_pct: float = 0.05,
    vol_d: float = None,
    tape: str = None,
) -> tuple:
    """
    Dinamik ATR, Tahta Derinliği, Rejim ve DARWIN EVRİM ÖĞRENİMİ Bazlı Kâr Al (TP) ve Zarar Kes (SL) Hesaplayıcı.
    Kullanıcı Direktifleri:
      - Sabit dar stop barajı (%1.5 - %2.5) imha edildi! Asgari SL: ATR x 1.8 (Minimum %3.5 - %4.5).
      - Kırılım ve füze yakalandığında kâr hedefleri (TP) dar %3'ten dinamik %4 - %7 bandına açılır.
      - Her varlık için tahta derinliği (Order Book Depth) ve grafiğin doğal ATR nefes payına göre esnek makas belirlenir.
      - Anlık iğnelerde stop olmamak için 3 Dakikalık Mum Kapanış Filtresi (Wick-Shield) korunur.
    """
    if entry_price <= 0:
        return (5.0 if is_crypto else 3.0), (4.0 if is_crypto else 1.8)

    # 1. Efektif ATR Yüzdesini Belirle
    if atr_pct is not None and atr_pct > 0:
        eff_atr_pct = float(atr_pct)
    elif atr_value > 0 and entry_price > 0:
        eff_atr_pct = (atr_value / entry_price) * 100.0
    else:
        # Fallback volatilite varsayımı
        eff_atr_pct = 2.8 if is_crypto else 1.6

    mode = (risk_mode or "AGGRESSIVE").upper()
    is_short_term = mode in ["SNIPER", "AGGRESSIVE"]

    # ========================================================
    # 2. DİNAMİK STOP-LOSS (SL) - AR-GE REFORMU (R:R DÜZELTMESİ)
    # ========================================================
    if is_crypto:
        # AR-GE REFORMU: Gece -%4.5 çöküş stoplarına son!
        # Kriptoda makul stop aralığı: %1.80 ile %2.40 bandı (Asimetrik Sermaye Koruma).
        sl_mult = 1.05 if is_short_term else 1.25
        calculated_sl = eff_atr_pct * sl_mult

        min_sl = 1.80
        max_sl = 2.40  # Asimetrik sermaye koruma mutlak tavanı: maks -%2.40
        sl_pct = max(min_sl, min(calculated_sl, max_sl))
    else:
        # Hisse Senetleri (NASDAQ / BIST): ATR çarpanı 1.25x - 1.45x
        sl_mult = 1.25 if is_short_term else 1.45
        calculated_sl = eff_atr_pct * sl_mult
        min_sl = 1.4
        max_sl = 3.2 if is_short_term else 4.5
        sl_pct = max(min_sl, min(calculated_sl, max_sl))

    # ========================================================
    # 🧬 3. DARWIN EVRİM ÖĞRENİMİ (WICK-EVADER) MODÜLÜ
    # ========================================================
    import json, os
    dyn_tp_modifier = 1.0
    dyn_sl_modifier = 1.0
    darwin_wick_multiplier = 1.0

    try:
        if os.path.exists("data/dynamic_thresholds.json"):
            with open("data/dynamic_thresholds.json", "r") as f:
                dyn = json.load(f)
                dyn_tp_modifier = dyn.get("tp_multiplier_adjustment", 1.0)
                dyn_sl_modifier = dyn.get("sl_multiplier_adjustment", 1.0)
    except Exception:
        pass

    try:
        if os.path.exists("data/darwin_genetics.json") and symbol != "UNKNOWN":
            with open("data/darwin_genetics.json", "r") as f:
                genetics = json.load(f)
                if symbol in genetics:
                    darwin_wick_multiplier = genetics[symbol].get("wick_multiplier", 1.0)
    except Exception:
        pass

    # 📐 DİNAMİK BANT: varlığın günlük oynaklığı (vol_d) biliniyorsa SL/TP ona göre (services/engine/dynamic_bands.py).
    # 15 dk ATR + sabit %1.8-2.4 bandı her kriptoya aynı makası veriyordu (sakin varlıkta geniş, oynakta gürültü stopu).
    if vol_d:
        from services.engine.dynamic_bands import vol_tp_sl, MIN_RR, SL_BOUNDS
        vb = vol_tp_sl(vol_d, "CRYPTO" if is_crypto else "STOCK", tape)
        if vb:
            # öğrenilmiş çarpanlar bandın üst sınırını delemez (zarar tavanı korunur)
            sl_v = min(vb["sl"] * dyn_sl_modifier * darwin_wick_multiplier, SL_BOUNDS["CRYPTO" if is_crypto else "STOCK"][1])
            tp_v = max(vb["tp"] * dyn_tp_modifier, sl_v * MIN_RR["CRYPTO" if is_crypto else "STOCK"])
            if regime in ["BEAR", "CRASH"]:
                tp_v = max(sl_v * MIN_RR["CRYPTO" if is_crypto else "STOCK"], tp_v * 0.85)
            logger.info(f"📐 [BANT TP/SL] {symbol} günlük oynaklık %{float(vol_d):.2f} | yön {tape or '?'} -> "
                        f"TP=%{tp_v:.2f} | SL=%{sl_v:.2f} | R:R={tp_v / sl_v:.2f}")
            return round(tp_v, 2), round(sl_v, 2)

    sl_pct = min(sl_pct * dyn_sl_modifier * darwin_wick_multiplier, 2.50 if is_crypto else 4.5)

    # ========================================================
    # 🚀 4. DİNAMİK KÂR HEDEFİ (TP) - SAĞLIKLI 1.5:1 - 2:1 R:R
    # ========================================================
    if is_crypto:
        # AR-GE REFORMU: R:R Oranı En Az 1.5 : 1 Lehimize!
        # Min TP1 hedefi en az +%3.0 - +%4.5, üst tavan %7.0
        min_tp = max(3.0 * dyn_tp_modifier, sl_pct * 1.50)
        max_tp = 7.0 * dyn_tp_modifier

        is_explosive = is_breakout or (volume_spike and volume_spike >= 2.0)
        if is_explosive:
            tp_mult = 2.0 if is_short_term else 2.3
            calculated_tp = max(4.2, eff_atr_pct * tp_mult) * dyn_tp_modifier
        else:
            tp_mult = 1.6 if is_short_term else 1.8
            calculated_tp = max(3.2, eff_atr_pct * tp_mult) * dyn_tp_modifier

        tp_pct = max(min_tp, min(calculated_tp, max_tp))
    else:
        tp_mult = (1.25 if is_short_term else 1.60) * dyn_tp_modifier
        calculated_tp = eff_atr_pct * tp_mult
        min_rr = 1.15 if is_short_term else 1.25
        min_tp = max(1.5, sl_pct * min_rr)
        max_tp = 3.5 if is_short_term else 6.0
        tp_pct = max(min_tp, min(calculated_tp, max_tp))

    # 5. Rejim Düzeltmeleri
    if regime in ["BEAR", "CRASH"]:
        tp_pct = max(min_tp * 0.9, tp_pct * 0.85)
    elif regime == "MEGA_BULL":
        tp_pct = min(max_tp, tp_pct * 1.10)

    logger.info(
        f"🎯 [DYNAMIC ATR TP/SL] entry={entry_price:.4f} ATR%={eff_atr_pct:.2f}% "
        f"({mode}/{regime}/{'CRYPTO' if is_crypto else 'STOCK'}) -> "
        f"TP=%{tp_pct:.2f} | SL=%{sl_pct:.2f} | R:R={tp_pct/sl_pct:.2f}"
    )
    return round(tp_pct, 2), round(sl_pct, 2)

class DynamicRiskManager:
    """TICK DÜZEYİNDE ÇIKIŞ YÖNETİMİ — R birimli TEK kural seti (services/risk_engine/dynamic_exit.py).

    Eskiden burada ikinci bir iz sürücü vardı: sabit yüzdeli basamaklar (kripto %2.8/%2.2/%1.8, hisse %1.5/%1.4/%1.0),
    8 saatlik sabit %2.5/%1.5 'boğma' ve 3xATR şandelyesi. Üç sorun:
      * varlığın oynaklığından bağımsızdı (sakin hissede geniş, oynak kriptoda gürültü stopu);
      * SL yalnız sıkılaştığı için arenada ölçülüp seçilen canlı politikayı (DYN_PLUS / DYN_HALF) sessizce eziyordu;
      * broker güncellemesi kâğıt kripto pozisyonda da gerçek Binance'e gidebiliyordu.
    Şimdi her tick, canlı politikanın aynı adımına (live_stream._dynamic_exit_step) devredilir: başa-baş, şandelye, kademe ve
    kâr-geri-verme hepsi girişteki risk mesafesine (R) göre ölçeklenir; girişteki TP/SL ise dinamik banttan (vol_d) gelir.
    Kripto tick'leri işlenmez: Alpaca kripto fiyatı Binance'ten farklıdır, kripto live_stream döngüsünde Binance fiyatıyla yönetilir.
    """

    def __init__(self):
        self.price_history = {}          # symbol -> {"high_water_mark": float}

    async def on_price_update(self, symbol: str, current_price: float):
        h = self.price_history.setdefault(symbol, {"high_water_mark": current_price})
        if current_price > h["high_water_mark"]:
            h["high_water_mark"] = current_price
        await self._evaluate_trailing_stop(symbol, current_price, h)

    async def _evaluate_trailing_stop(self, symbol: str, current_price: float, history: dict):
        from services.market_feed.live_stream import live_trade_manager

        pos = next((p for p in live_trade_manager.positions.values() if p.symbol == symbol and p.status == "OPEN"), None)
        if pos is None or pos.market == "CRYPTO" or pos.side != "BUY":
            return
        if current_price > float(getattr(pos, "highest_price_seen", 0.0) or 0.0):
            pos.highest_price_seen = current_price
        old_sl, old_tp = pos.stop_loss_price, pos.target_profit_price
        try:
            live_trade_manager._dynamic_exit_step(pos, float(current_price), symbol)
        except Exception as e:
            logger.debug(f"[DİNAMİK ÇIKIŞ/TICK] {symbol}: {e}")
            return
        if pos.stop_loss_price != old_sl or pos.target_profit_price != old_tp:
            await self._notify_ui(symbol, pos)

    async def _notify_ui(self, symbol: str, position):
        try:
            from routers.websocket_router import manager
            await manager.broadcast({
                "type": "DYNAMIC_SPREAD_UPDATE",
                "symbol": symbol,
                "new_sl": position.stop_loss_price,
                "new_tp": position.target_profit_price,
                "message": f"🤖 Dinamik çıkış: {symbol} SL ${position.stop_loss_price:.4f} / TP ${position.target_profit_price:.4f}"
            })
        except Exception:
            pass

dynamic_risk_manager = DynamicRiskManager()
