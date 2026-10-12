"""
Balina Panik İğnesi & Likidasyon Avı Radarı (Whale Panic Wick & Liquidation Hunter)
===================================================================================
Kripto çöküş ve panik rejimlerinde piyasa yapıcıların ve balinaların attığı iğneleri (wicks),
sarkma mesafelerini (% düşüş), likidasyon süpürmelerini ve tabandan dönüş (emilim)
davranışlarını ölçümleyen kantitatif dedektör.

Temel Doktrin:
1. Düşen Bıçak Tespiti (Falling Knife): İğne henüz tabana oturmamışken (WAI < 40, XR < 0.9)
   asla dip aranmaz, sermaye nakit kalkanıyla (%100) korunur.
2. Balina Emilim İğnesi (Whale Absorption Wick): İğne atılıp likidasyon süpürüldükten sonra,
   klimaks hacim (Vol >= 1.5x) ve taker alıcı üstünlüğü (XR >= 1.15) ile tabandan tepki
   verildiğinde (WAI >= 65), asimetrik risk/ödül fırsatları belirlenir.
3. İğne Mesafesi ve Seviyesi Analitiği: Ortalama balina iğnesi mesafesini hesaplayarak
   Darwinist evrim motoruna (hafızaya) işler.
"""

import time
from typing import Dict, Any, List, Optional
from core.logger import logger


class WhaleWickDetector:
    def __init__(self):
        self.last_analysis_time: float = 0.0
        self.last_universe_stats: Dict[str, Any] = {}

    def analyze_asset_wick(self, sym: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Tek bir varlığın anlık iğne (wick) derinliğini, mesafesini ve balina emilimini ölçer.
        """
        price = float(data.get("price", 0.0) or 0.0)
        if price <= 0.0:
            return {"status": "INVALID_PRICE"}

        # 24 Saatlik / Günlük Uçlar
        daily_open = float(data.get("daily_open") or data.get("candle_open") or price)
        daily_high = float(data.get("daily_high") or data.get("high") or price)
        daily_low = float(data.get("daily_low") or data.get("low") or price)

        # 15m Mum Uçları
        c_open = float(data.get("candle_open") or price)
        c_high = float(data.get("candle_high") or price)
        c_low = float(data.get("candle_low") or price)

        chg_pct = float(data.get("change_pct", 0.0) or data.get("change", 0.0) or 0.0)
        vol_ratio = float(data.get("volume_ratio", 1.0) or 1.0)
        xray_ratio = float(data.get("xray_ratio") or 1.0) if data.get("xray_ratio") is not None else 1.0

        # 1. 24h İğne Sarkma Mesafesi (Needle Depth %): Open'dan Low'a kadar olan toplam sarkma
        daily_needle_depth_pct = 0.0
        if daily_open > 0 and daily_low > 0:
            daily_needle_depth_pct = round(((daily_open - daily_low) / daily_open) * 100.0, 2)

        # 2. İğne Dip Noktasından Geri Tepme % (Rebound from Low)
        rebound_pct = 0.0
        if daily_low > 0 and price >= daily_low:
            rebound_pct = round(((price - daily_low) / daily_low) * 100.0, 2)

        # 3. 24h Mum Alt Fitil (İğne) Oranı: (Price - Low) / (High - Low)
        total_daily_range = daily_high - daily_low
        daily_wick_ratio = 0.0
        if total_daily_range > 0:
            daily_wick_ratio = round((price - daily_low) / total_daily_range, 3)

        # 4. 15m Mum Alt Fitil Oranı
        c_range = c_high - c_low
        c_body_bottom = min(c_open, price)
        c_wick_drop = max(0.0, c_body_bottom - c_low)
        c_wick_ratio = round(c_wick_drop / c_range, 3) if c_range > 0 else 0.0
        c_wick_drop_pct = round((c_wick_drop / c_body_bottom * 100.0), 2) if c_body_bottom > 0 else 0.0

        # 5. Balina Emilim İndeksi (Whale Absorption Index - WAI: 0 - 100)
        # Formül: Rebound Gücü + Klimaks Hacim + Taker Alıcı Üstünlüğü
        wai_score = 0.0
        if rebound_pct > 0:
            wai_score += min(35.0, rebound_pct * 7.0)
        wai_score += min(35.0, max(0.0, (vol_ratio - 1.0) * 20.0))
        wai_score += min(30.0, max(0.0, (xray_ratio - 0.9) * 40.0))
        wai_score = round(min(100.0, max(0.0, wai_score)), 1)

        # 6. Balina İğne Davranış Sınıflandırması
        if chg_pct <= -15.0:
            behavior = "CAPITULATION_CASCADE"
            behavior_label = "💥 AŞIRI KAPİTÜLASYON / LİKİDASYON SELİ"
        elif chg_pct <= -2.0 and rebound_pct < 0.6 and xray_ratio < 0.95:
            behavior = "FALLING_KNIFE_ACTIVE"
            behavior_label = "🔪 DÜŞEN BIÇAK (İĞNE HENÜZ BİTMEDİ - TEHLİKE!)"
        elif (rebound_pct >= 1.8 or c_wick_ratio >= 0.45) and vol_ratio >= 1.3 and xray_ratio >= 1.10:
            behavior = "WHALE_WICK_ABSORBED"
            behavior_label = "🐋 BALİNA İĞNESİ EMİLİMİ (LİKİDASYON TOPLANDI)"
        elif rebound_pct <= 0.4 and chg_pct < 0:
            behavior = "SUPPORT_SWEEP_TEST"
            behavior_label = "⚡ DİP TESTİ / STOP AVCILIĞI"
        else:
            behavior = "NORMAL_RANGE"
            behavior_label = "⚖️ NORMAL DALGALANMA"

        return {
            "symbol": sym,
            "price": price,
            "daily_open": daily_open,
            "daily_high": daily_high,
            "daily_low": daily_low,
            "change_pct": chg_pct,
            "daily_needle_depth_pct": daily_needle_depth_pct,
            "rebound_from_low_pct": rebound_pct,
            "daily_wick_ratio": daily_wick_ratio,
            "c_wick_drop_pct": c_wick_drop_pct,
            "c_wick_ratio": c_wick_ratio,
            "volume_ratio": vol_ratio,
            "xray_ratio": xray_ratio,
            "wai_score": wai_score,
            "behavior": behavior,
            "behavior_label": behavior_label,
            "needle_floor_level": daily_low,
            "stop_loss_anchor": round(daily_low * 0.992, 8) if daily_low > 0 else 0.0
        }

    def analyze_universe_wicks(self, market_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Tüm kripto evrenini tarayarak balina iğnesi derinliklerini ve piyasa çöküş anatomisini çıkarır.
        """
        now = time.time()
        cryptos = {k: v for k, v in market_data.items() if v.get("market") == "CRYPTO" and isinstance(v, dict)}
        if not cryptos:
            return {
                "status": "NO_CRYPTO_DATA",
                "panic_regime": False,
                "summary": "Kripto verisi bulunamadı."
            }

        analyzed_items = []
        for sym, d in cryptos.items():
            wick_info = self.analyze_asset_wick(sym, d)
            if wick_info.get("status") != "INVALID_PRICE":
                analyzed_items.append(wick_info)

        if not analyzed_items:
            return {"status": "EMPTY_ANALYSIS"}

        total_count = len(analyzed_items)
        neg_count = sum(1 for x in analyzed_items if x["change_pct"] < 0)
        bleeding_ratio = round((neg_count / total_count * 100.0), 1)

        heavy_drops = [x for x in analyzed_items if x["change_pct"] <= -2.0]
        severe_drops = [x for x in analyzed_items if x["change_pct"] <= -4.5]
        heavy_drop_ratio = round((len(heavy_drops) / total_count * 100.0), 1)

        # Ortalama İğne Sarkma Mesafesi (Sadece negatif veya nötr olanların dip sarkması)
        dropping_items = [x for x in analyzed_items if x["daily_needle_depth_pct"] > 0]
        avg_needle_depth = round(
            sum(x["daily_needle_depth_pct"] for x in dropping_items) / len(dropping_items), 2
        ) if dropping_items else 0.0

        # Ortalama Dipten Dönüş (Rebound)
        avg_rebound = round(
            sum(x["rebound_from_low_pct"] for x in analyzed_items) / total_count, 2
        ) if total_count > 0 else 0.0

        # En derin iğne atanlar (Maksimum Likidasyon Avı)
        sorted_by_needle = sorted(analyzed_items, key=lambda x: x["daily_needle_depth_pct"], reverse=True)
        max_needle_asset = sorted_by_needle[0] if sorted_by_needle else None

        # Sınıflandırma Sayımları
        falling_knives = [x for x in analyzed_items if x["behavior"] in ["FALLING_KNIFE_ACTIVE", "CAPITULATION_CASCADE"]]
        absorbed_wicks = [x for x in analyzed_items if x["behavior"] == "WHALE_WICK_ABSORBED"]
        support_tests = [x for x in analyzed_items if x["behavior"] == "SUPPORT_SWEEP_TEST"]

        # Panik Çöküş Skoru (0 - 100)
        panic_score = min(100.0, round(
            (len(severe_drops) * 12.0) + (heavy_drop_ratio * 1.5) + (bleeding_ratio * 0.4), 1
        ))

        is_panic_regime = (panic_score >= 40.0) or (len(severe_drops) >= 2) or (heavy_drop_ratio >= 18.0)

        summary_msg = (
            f"🚨 ÇÖKÜŞ & BALİNA İĞNESİ PANİĞİ: {len(severe_drops)} ağır çöküş, "
            f"Ortalama İğne: %{avg_needle_depth}, En Derin İğne: {max_needle_asset['symbol']} (%{max_needle_asset['daily_needle_depth_pct']}). "
            f"{len(falling_knives)} aktif düşen bıçak engellendi!"
            if is_panic_regime else
            f"⚖️ PİYASA DENGEDE: Ortalama İğne: %{avg_needle_depth}, Panik Skoru: {panic_score}."
        )

        result = {
            "timestamp": now,
            "total_assets_scanned": total_count,
            "bleeding_ratio": bleeding_ratio,
            "heavy_drop_count": len(heavy_drops),
            "severe_crash_count": len(severe_drops),
            "panic_score": panic_score,
            "is_panic_regime": is_panic_regime,
            "avg_needle_depth_pct": avg_needle_depth,
            "avg_rebound_pct": avg_rebound,
            "max_needle_asset": max_needle_asset,
            "falling_knives_count": len(falling_knives),
            "falling_knives": falling_knives[:8],
            "absorbed_wicks_count": len(absorbed_wicks),
            "absorbed_wicks": absorbed_wicks[:8],
            "support_tests_count": len(support_tests),
            "summary": summary_msg,
            "defense_verdict": "🛡️ NAKİT KORUMA (ÇELİK KALKAN)" if is_panic_regime else "⚔️ TİCARET SERBEST"
        }

        self.last_analysis_time = now
        self.last_universe_stats = result
        return result


whale_wick_detector = WhaleWickDetector()
