"""
ADİL SIRALAMA YARDIMCILARI — Dinamik Hedef Liste (muazzam fırsat) yarışı için SAF fonksiyonlar
=============================================================================================
Amaç (kullanıcı ilkesi): "Yükselmemiş, yükselmeye EN YAKIN aday öne geçsin; yüksekten / iğne öncesi
alınmasın." Bu modül market_router'daki skorlamanın mantık sapmalarını düzeltir ve ağ/IO gerektirmez
(tek başına test edilebilir).

Düzeltilen sapmalar:
  F1  Veri-bloklu (DATA_BLOCKED) varlık semantik olarak tier 4 çıkıp skoru 0 iken podyumun 1.si olabiliyordu.
  F2  Skor 5-95 aralığına kırpıldığı için üst uçta eşitlik oluyor, gerçek lider histerezis/sıra şansına kalıyordu
      -> kırpılmamış `rank_key` ile sıralama.
  F3  Eksik RSI verisi 50.0 varsayılıyor ve İDEAL bölge (tam puan) alıyordu -> eksik veri nötr (0.40) puan alır.
  F4  Yay-gerilmiş (spring) dip adayı RSI 40-46'da yalnızca 0.40 alıyordu; oysa "henüz yükselmemiş" en saf
      adaydır -> alt bantta 0.80 tabanı.
  F5  Podyuma (ilk 4) tier<2 (geç kalınmış / izlemede) varlıklar, ilk 4 dolmadığında giriyordu ve
      Darwin podyum izleyicisi onları 'seçim' sayıyordu -> yalnızca podyum-uygun adaylar.
  F6  Darwin bonusu FOMO tavanlarından SONRA ekleniyordu (tavan delinirdi) ve sınırsızdı -> sınırlı + tavan öncesi.
  F7  'Yükselmemiş' ölçüsü yalnız günlük % değişim + RSI idi; son 1s/4s'te zaten fırlamış (ivmelenmiş) varlık "erken" sayılıyordu
      -> accel_reasons(): 1s/4s/24s değişim limitleri (router + arena ORTAK kaynak).
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List

TIER_BLOCKED = -1          # veri bloklu: her zaman en sonda
PODIUM_MIN_TIER = 2        # ilk 4'e girebilmek için asgari rütbe (BİRİKİM / GÖRECELİ GÜÇ / FÜZE / VCP)
DARWIN_BOOST_MIN, DARWIN_BOOST_MAX = -8.0, 5.0
LATE_PHASES = {"LATE_MOMENTUM", "TRAP_DISTRIBUTION", "PANIC_DUMP"}


# İVME LİMİTLERİ (% değişim). Aşan varlık zaten hareket etmiştir: 'erken tespit' değil 'geç kalınmış' sayılır.
# Değerler TAHMİNDİR (kripto 1s oynaklığı hisseden yüksek); arena kayıtları (ctx) ve kaçırılan-patlama denetimiyle doğrulanıp ayarlanmalı.
ACCEL_LIMITS = {
    "CRYPTO": {"chg_1h": 2.5, "chg_4h": 5.0, "chg_24h": 9.0},
    "NASDAQ": {"chg_1h": 1.5, "chg_4h": 3.0, "chg_24h": 6.0},
    "BIST": {"chg_1h": 1.5, "chg_4h": 3.0, "chg_24h": 6.0},
}


# DEVAM MOMENTUMU ("yükselmiş ama bitmemiş") eşikleri TAHMİNDİR: tek bir gevşeklik düğmesi (cont_slack, 0=sıkı .. 1=gevşek) ile
# öğrenme yöneticisi tarafından arena sonuçlarına göre küçük adımla ayarlanır (learning_governor.tune_cont_slack). Varsayılan 0.5:
# %8 / RSI 66 / ivme 1.6x / yol %3.
CONT_SLACK_DEFAULT = 0.5
_CONT_STRICT = {"max_chg": 5.0, "max_rsi": 60.0, "accel_scale": 1.0, "min_runway": 5.0}
_CONT_LOOSE = {"max_chg": 11.0, "max_rsi": 72.0, "accel_scale": 2.2, "min_runway": 1.0}
CONT_MAX_POS_IN_CANDLE = 0.95


def cont_limits(slack=None) -> Dict[str, float]:
    """cont_slack -> DEVAM eşikleri (doğrusal aradeğer). slack verilmezse learned_params'tan (yoksa 0.5)."""
    if slack is None:
        try:
            from services.engine import learned_params
            slack = learned_params.get("cont_slack", CONT_SLACK_DEFAULT)
        except Exception:
            slack = CONT_SLACK_DEFAULT
    try:
        sl = max(0.0, min(1.0, float(slack)))
    except (TypeError, ValueError):
        sl = CONT_SLACK_DEFAULT
    return {k: round(_CONT_STRICT[k] + (_CONT_LOOSE[k] - _CONT_STRICT[k]) * sl, 3) for k in _CONT_STRICT}


def real_runway(atr_pct, dist_ema200_4h=None, dist_ema200_1d=None, swing_wall_pct=None) -> Dict[str, Any]:
    """GERÇEK yol: oynaklık payı (ATR x 2.2) ile üstteki en yakın duvarın küçüğü.
    Eski runway 'son 60 dk mumunun tepesine uzaklık'tı (saatlik tepe direnç değil, kırılırsa yol açılır). Duvarlar:
      * EMA200 duvarı: fiyatın ALTINDA kaldığı 4s/1g EMA200 (dist<0 -> duvara %|dist| var; 12%'den uzak yok sayılır).
      * Salınım duvarı (swing_wall_pct): son 48 saatin en yakın pivot tepesi/zirvesi (wall_cache; fiyatın üstünde, %0.3-12).
    wall_ema yalnız EMA200 duvarıdır: VCP/erken füze 'önü açık' kapısı onu kullanır (sıkışma zaten aralık içindedir; aralık tepesi kırılım hedefidir,
    engel sayılmaz). wall (tüm duvarların en yakını) yalnızca 'yükselmiş' DEVAM adayının yolunu kısıtlar. Ölçülemediyse ceza yok (None).
    Dönen: {room, vol_room, wall, wall_ema, wall_swing, src}."""
    try:
        vol_room = max(0.0, float(atr_pct)) * 2.2
    except (TypeError, ValueError):
        vol_room = 0.0
    ema_walls = []
    for d in (dist_ema200_4h, dist_ema200_1d):
        try:
            f = float(d)
        except (TypeError, ValueError):
            continue
        if f == f and -12.0 <= f < -0.05:
            ema_walls.append(-f)
    wall_ema = min(ema_walls) if ema_walls else None
    wall_swing = None
    try:
        sw = float(swing_wall_pct)
        if sw == sw and 0.3 <= sw <= 12.0:
            wall_swing = sw
    except (TypeError, ValueError):
        pass
    cands = [w for w in (wall_ema, wall_swing) if w is not None]
    wall = min(cands) if cands else None
    room = vol_room if wall is None else min(vol_room, wall)
    src = "ATR" if wall is None else ("ATR+EMA200" if wall_swing is None else ("ATR+SWING" if wall_ema is None else "ATR+EMA200+SWING"))
    r = lambda v: None if v is None else round(v, 2)
    return {"room": round(room, 2), "vol_room": round(vol_room, 2), "wall": r(wall), "wall_ema": r(wall_ema), "wall_swing": r(wall_swing), "src": src}


MICRO_FLOW_VOLR, MICRO_FLOW_CMF = 1.5, 0.05     # 5 dk mikro akış kanıtı (XR yokken / CMF(15dk) henüz dönmemişken): hacim ve para girişi
BREAKOUT_HAIRCUT = 0.6                         # duvar altı 'kırılım denemesi': ATR payının yalnız %60'ı yol sayılır (duvar henüz kırılmadı)


def micro_flow(volr_5, cmf_5) -> bool:
    try:
        return float(volr_5) >= MICRO_FLOW_VOLR and float(cmf_5) >= MICRO_FLOW_CMF
    except (TypeError, ValueError):
        return False


def breakout_runway(rr: Dict[str, Any], micro_ok: bool, min_runway: float):
    """Salınım duvarı yolu kısaltıyor ama 5 dk hacim+para girişi kırılımı onaylıyorsa (ve EMA200 duvarı yoksa) yol, ATR payının %60'ı olarak
    sayılır. Dönen: (etkin_yol, kırılım_denemesi_mi). Duvarın ALTINDA hacimli yükselen = aranan 'kırılım' adayı; duvar tek başına eleme sebebi değildir."""
    room = rr.get("room") or 0.0
    wall, wall_ema, vol_room = rr.get("wall"), rr.get("wall_ema"), rr.get("vol_room") or 0.0
    if room >= min_runway or wall is None or not micro_ok or (wall_ema is not None and wall_ema < min_runway):
        return room, False
    eff = vol_room * BREAKOUT_HAIRCUT
    return (eff, True) if eff >= min_runway and eff > room else (room, False)


def is_continuation(*, chg_pct, rsi, peak_drawdown_pct, pos_in_candle, runway_pct, vol_ratio, cmf, xray_ratio,
                    is_green_candle, is_trap, tape_block, accel_wide, limits=None, flow_micro=False) -> bool:
    """'Yükselmiş ama bitmiş değil' aday: kâr alma/tükenme belirtisi yok (iğne yok, RSI aşırı değil, 1s/4s ivme aşırı değil),
    alım akışı ölçülü olarak baskın (XR>=1.10 veya CMF>=0.04, hacim >=1.3x) ve önünde temiz yol var (runway_pct: GERÇEK yol).
    Geç kalınmış değil, ERKEN de değil: podyumda rütbe 2'de BİRİKİM/GÖRECELİ GÜÇ ile skorla yarışır (kapıdan değil)."""
    lim = limits or cont_limits()
    return bool(
        0.0 <= chg_pct <= lim["max_chg"]
        and rsi <= lim["max_rsi"]
        and peak_drawdown_pct <= lim.get("max_wick", 1.2)
        and pos_in_candle <= CONT_MAX_POS_IN_CANDLE
        and runway_pct >= lim["min_runway"]
        and vol_ratio >= 1.3
        and cmf >= 0.0
        and (xray_ratio >= 1.10 or cmf >= 0.04 or flow_micro)
        and is_green_candle
        and not is_trap
        and not tape_block
        and not accel_wide
    )


def continuation_diagnosis(*, chg_pct, rsi, peak_drawdown_pct, pos_in_candle, runway_pct, vol_ratio, cmf, xray_ratio,
                           is_green_candle, is_trap, tape_block, accel_wide, limits=None, flow_micro=False,
                           accel_txt: str = "") -> List[Dict[str, str]]:
    """is_continuation'ın BAŞARISIZ olduğu koşulların okunur listesi ({code, text}); boş = hepsi geçti. Panel 'neden elendi' şeridi ve
    kapı bazlı kaçırma sayacı bunu kullanır (hangi kapı en çok yükseleni kaçırıyor -> eşik kanıtı)."""
    lim = limits or cont_limits()
    out: List[Dict[str, str]] = []

    def bad(code, text):
        out.append({"code": code, "text": text})

    if chg_pct < 0.0 or chg_pct > lim["max_chg"]:
        bad("CHG", f"Değişim %{chg_pct:+.1f} (sınır %0-{lim['max_chg']:.1f})")
    if rsi > lim["max_rsi"]:
        bad("RSI", f"RSI {rsi:.1f} > {lim['max_rsi']:.0f}")
    if peak_drawdown_pct > lim.get("max_wick", 1.2):
        bad("WICK", f"İğne %{peak_drawdown_pct:.1f} > {lim.get('max_wick', 1.2):.1f}")
    if pos_in_candle > CONT_MAX_POS_IN_CANDLE:
        bad("POS", "Aralığın en tepesinde")
    if runway_pct < lim["min_runway"]:
        bad("RUNWAY", f"Yol %{runway_pct:.1f} < %{lim['min_runway']:.1f} (üstte duvar)")
    if vol_ratio < 1.3:
        bad("VOL", f"Hacim {vol_ratio:.1f}x < 1.3x")
    if cmf < 0.0:
        bad("CMF", f"CMF {cmf:.2f} negatif (para çıkışı)")
    if not (xray_ratio >= 1.10 or cmf >= 0.04 or flow_micro):
        bad("FLOW", f"Alım akışı kanıtı yok (CMF {cmf:.2f}, XR {'yok' if not xray_ratio or xray_ratio == 1.0 else f'{xray_ratio:.2f}'})")
    if not is_green_candle:
        bad("GREEN", "Kısa vadeli yön negatif (1s düşüşte)")
    if is_trap:
        bad("TRAP", "Dağıtım tuzağı (taker satış baskın)")
    if tape_block:
        bad("TAPE", "Piyasa zayıf, rölatif güç yetersiz")
    if accel_wide:
        bad("ACCEL", f"İvme aşırı {accel_txt}".strip())
    return out


def accel_reasons(chg_1h, chg_4h, chg_24h, market: str = "CRYPTO", scale: float = 1.0) -> List[str]:
    """Limiti aşan ufukların listesi (boş = ivmelenmemiş). Eksik (None) ufuk ATLANIR: veri uydurulmaz.
    scale: limitlerin ek çarpanı (DEVAM adayı 'hâlâ yolu var' kapısı cont_limits()["accel_scale"] ile daha geniş bakar)."""
    lim = ACCEL_LIMITS.get(str(market).upper(), ACCEL_LIMITS["CRYPTO"])
    try:
        from services.engine import learned_params
        sc = float(learned_params.get("accel_scale", 1.0))   # öğrenme yöneticisi, giriş sonuçlarına göre [0.6, 1.4] içinde ayarlar
        lim = {k: v * sc for k, v in lim.items()}
    except Exception:
        pass
    lim = {k: v * scale for k, v in lim.items()}
    out = []
    for name, v in (("chg_1h", chg_1h), ("chg_4h", chg_4h), ("chg_24h", chg_24h)):
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if f == f and f > lim[name]:
            out.append(f"{name}{f:+.1f}%")
    return out


def rsi_raw_value(rsi: float, has_rsi: bool = True) -> float:
    """RSI diliminin ham (0-1) değeri. Eksik RSI nötr (0.40) puan alır, ideal bölge gibi ödüllendirilmez."""
    if not has_rsi:
        return 0.40
    if rsi < 35:
        return 0.05
    if rsi < 46:
        return 0.40
    if rsi <= 58:
        return 1.00
    if rsi <= 64:
        return 0.70
    if rsi <= 70:
        return 0.25
    return 0.00


def spring_floor(rsi_raw: float, rsi: float, is_spring_setup: bool, has_rsi: bool = True) -> float:
    """Yay-gerilmiş (sıkışmış, CMF/XR ≥ nötr, yeşil mum) dip adayı için 40-46 RSI alt bandında taban."""
    if has_rsi and is_spring_setup and 40.0 <= rsi < 46.0:
        return max(rsi_raw, 0.80)
    return rsi_raw


def gate_tier(tier: int, decision_gate: str) -> int:
    """Veri kapısı kapalıysa rütbe ne olursa olsun en sona."""
    return TIER_BLOCKED if decision_gate == "DATA_BLOCKED" else int(tier)


def clamp_darwin_boost(boost: float) -> float:
    return max(DARWIN_BOOST_MIN, min(DARWIN_BOOST_MAX, float(boost or 0.0)))


def apply_fomo_caps(score: float, chg_pct: float) -> float:
    """Aşırı primli varlıkların tavanı (Darwin bonusu EKLENDİKTEN SONRA uygulanır -> delinmez)."""
    if chg_pct > 15.0:
        return min(score, 35.0)
    if chg_pct > 8.0:
        return min(score, 50.0)
    return score


def podium_eligible(item: Dict[str, Any]) -> bool:
    return (
        int(item.get("tier", 0) or 0) >= PODIUM_MIN_TIER
        and item.get("decision_gate", "ALLOW_ENTRY") == "ALLOW_ENTRY"
        and item.get("momentum_phase") not in LATE_PHASES
    )


def podium(items: Iterable[Dict[str, Any]], n: int = 4) -> List[Dict[str, Any]]:
    """Sıralı listeden yalnızca podyum-uygun ilk n kayıt (sıra korunur)."""
    out = []
    for it in items:
        # Router kapıları (rejim kovalama, davranış atlası...) bayrağı False yaptıysa podyum sayılmaz
        if it.get("podium_eligible", True) is not False and podium_eligible(it):
            out.append(it)
            if len(out) >= n:
                break
    return out


def sort_key(item: Dict[str, Any], prev_rank: int = 999, hysteresis: float = 2.5):
    """(tier, kırpılmamış skor + histerezis). Rütbe kapıdır; rütbe İÇİNDE gerçek skor farkı belirler."""
    tier = int(item.get("tier", 1))
    score = item.get("rank_key")
    if score is None:
        score = item.get("confidence_score", 0.0)
    score = float(score or 0.0)
    pk_dd = float(item.get("peak_drawdown_pct", 0.0) or 0.0)
    if tier == 2 and prev_rank <= 4 and pk_dd <= 2.0:
        score += hysteresis
    rr = item.get("runway_real")
    runway = float((rr if rr is not None else item.get("runway_pct")) or 0.0)   # gerçek yol (ATR+duvarlar); yoksa eski
    return (tier, score, runway)      # eşitlikte önünde daha çok temiz yol olan öne


# ── Toksik (meme / stablecoin) filtre: alt-string eşleşmesi meşru varlıkları eliyordu ─────────────────────
# Örn. 'BBBUSDT' içinde 'BUSD', 'REACTUSDT' içinde 'ACT', NASDAQ 'CAT' içinde 'CAT' -> haksız engel.
import re as _re

TOXIC_KEYWORDS = [
    "PAXG", "USDTUSD", "USDC", "TUSD", "BUSD", "DAI", "FDUSD", "XAUT", "EURUSD", "GBPUSD",
    "DOGE", "SHIB", "PEPE", "WIF", "BONK", "FLOKI", "MEME", "BOME", "PEOPLE", "TURBO",
    "NEIRO", "BABYDOGE", "POPCAT", "BRETT", "MEW", "TRUMP", "MUBARAK", "1000SATS", "1000RATS",
    "MYRO", "ACT", "PNUT", "GOAT", "PONKE", "GIGA", "SPX", "CAT", "DOGS",
    "RLUSD", "PYUSD", "USDE", "USD0", "USDD", "GUSD", "LUSD", "USDX", "FRAX", "EURA", "EURR", "UUSDT", "XUSD",
]
_QUOTES = ("USDT", "USDC", "FDUSD", "BUSD", "TUSD", "USD")
_MULT = _re.compile(r"^(1000000|100000|10000|1000|1M)")


def _crypto_like(sym: str, market: str = "") -> bool:
    if market:
        return market.upper() == "CRYPTO"
    return sym.endswith(_QUOTES)


def is_toxic_crypto_symbol(symbol: str, market: str = "") -> bool:
    """Kısa (≤4) anahtarlar yalnızca TABAN varlık adıyla birebir; uzun anahtarlar taban adda alt-string.
    NASDAQ/BIST sembolleri bu filtreye girmez."""
    sym = str(symbol or "").upper().replace("BINANCE:", "").replace("CRYPTO:", "")
    if not sym or not _crypto_like(sym, market):
        return False
    if sym in TOXIC_KEYWORDS:
        return True
    base = sym
    for q in _QUOTES:
        if base.endswith(q) and len(base) > len(q):
            base = base[: -len(q)]
            break
    base = _MULT.sub("", base) or base
    # Sabit/sentetik USD tabanlı varlıklar (RWUSD, AUSD, USD1...): fiyatı sabit, "yükselme adayı" olamaz
    if (len(base) > 3 and base.endswith("USD")) or (base.startswith("USD") and base[3:4].isdigit()):
        return True
    for k in TOXIC_KEYWORDS:
        if len(k) <= 4:
            if base == k:
                return True
        elif k in base or k in sym:
            return True
    return False


def sanitize_xray(v):
    """Taker X-Ray oranı: None/NaN/≤0 (ör. -1.0 'yükleniyor/ban' sentinel'i) -> None (eksik veri).
    Eskiden -1.0 doğrudan 'satıcı baskısı' sanılıp ölümcül-tuzak (tier 0) tetikleyebiliyordu."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f or f <= 0.0:
        return None
    return f
