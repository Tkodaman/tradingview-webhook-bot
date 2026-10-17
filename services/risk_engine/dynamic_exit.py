"""
DİNAMİK ÇIKIŞ YÖNETİMİ — pozisyon alındıktan sonra kaderine terk edilmez; anlık koşullara göre SL/TP yeniden hesaplanır
========================================================================================================================
SAF fonksiyon (ağ/IO yok, test edilebilir). Gerçek paper pozisyon döngüsü (live_stream) ve arena izleyicisi AYNI kuralları kullanır;
böylece arenada öğrenilen çıkış davranışı canlıdakiyle birebir aynıdır.

İLKELER
  * SL YALNIZCA SIKILAŞIR (ratchet): hiçbir kural stopu gevşetmez / uzağa almaz. Zarar tavanı girişte belirlenen seviyeyi aşamaz.
  * Stop güncel fiyata asla çok yakın konmaz (gürültü stopu): kripto ATR'sinin altında değil.
  * TP hem daralabilir (koşullar bozulursa / oynaklık çökerse hedef gerçekçi değildir) hem genişleyebilir (oynaklık patlarsa, sınırlı).
    Kısmi kâr (moonbag) alındıysa TP'ye dokunulmaz.
  * Girdi eksikse (ATR/tape ölçülemedi) o kural atlanır; uydurma değer yok.

KURALLAR (eşikler TAHMİNDİR; arena `dx_rules` karnesiyle ayarlanmalı)
  R1 BAŞA-BAŞ+      : hedefe ilerleme p >= 0.45  -> SL >= giriş + (maliyet+0.1)%
  R2 ŞANDELYE İZİ   : p >= 0.65 -> SL >= zirve - k*ATR (k 1.2; p>=0.9: 0.9; piyasa RISK_OFF ise -0.2)
  R3 ZAMAN ÇÜRÜMESİ : süre >= %50 ve p < 0.25 (tez işlemiyor) -> risk mesafesi süre doldukça %40'a kadar daralır
  R4 PİYASA BOZULDU : giriş sonrası tape RISK_OFF'a döndü ve pozisyon zararda/başabaşta -> SL >= fiyat - 1 ATR
  T1 GENİŞLE        : ATR girişin 1.5 katını aştı, p < 0.5, piyasa RISK_OFF değil -> TP mesafesi oynaklıkla orantılı (en çok 1.5x)
  T2 DARALT (bozuk) : p >= 0.5 ve (piyasa RISK_OFF veya süre >= %80) -> TP mesafesi %80'e
  T3 DARALT (sakin) : ATR girişin %60'ının altına çöktü, süre >= %40, p < 0.5 -> TP mesafesi oynaklıkla orantılı (en az 0.6x)
  -- DYN_PLUS politikasında ek kurallar (SL yine yalnız sıkılaşır) --
  R5 KÂR GERİ VERME : zirve kâr >= 1R ise zirve kârın %40'ından fazlası geri verilmez (SL >= giriş + 0.6*(zirve-giriş))
  R6 BAŞARISIZ KIRILIM SİGORTASI : giriş rütbesi >= 3 (hızlı hareket beklenen) ve süre >= %25 iken ilerleme < 0.15 -> SL >= giriş - 0.5*risk
  R7 MAKRO KİLİT    : makro radar seviyesi >= 2 ve pozisyon maliyet üstü kârdaysa SL >= max(başa-baş+, fiyat - 1 ATR)
  KADEME            : +1R'de pozisyonun 1/3'ü satılır (ladder_due); kalan TP'de moonbag + iz sürücüyle koşar
  BAŞA-BAŞ TABANI   : zirve kâr be_min_pct'in (varlık profili; kripto >= %2) altındayken HİÇBİR kural SL'yi girişe/üstüne taşıyamaz
                      (kullanıcı kuralı: "+%2 kâr görmeden başa-baş alınmaz"). Girişin ALTINDAKİ zarar azaltıcı sıkılaştırmalar serbesttir.
POLİTİKALAR: FIXED (yalnız ilk TP/SL), TRAIL (eski iz sürücü), DYN (R1-R4, T1-T3), DYN_PLUS (DYN + R5-R7 + kademe). Hangisinin canlıda
kullanılacağını öğrenme yöneticisi (learning_governor) arena politika turnuvasının eşleşmiş farklarıyla OTOMATİK seçer.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

ENABLED = os.getenv("DYNAMIC_EXIT", "1") not in ("0", "false", "False")

P_BE, P_TRAIL, P_TIGHT = 0.45, 0.65, 0.90
K_TRAIL, K_TIGHT, K_RISK_OFF_DELTA = 1.2, 0.9, 0.2
DECAY_START, DECAY_FLOOR = 0.5, 0.40
P_STALL = 0.25
VOL_UP, VOL_DOWN = 1.5, 0.6
TP_EXT_CAP, TP_FLOOR_SCALE = 1.5, 0.6
MIN_GAP = 0.002                      # stop güncel fiyatın en az %0.2 altında
DECAY_CAP_GAP = 0.004                # zaman çürümesi stopu fiyatın en çok %0.4 altına gelebilir
CHANGE_EPS = 1e-4                    # göreli: bundan küçük değişim 'değişiklik' sayılmaz
POLICIES = ("FIXED", "TRAIL", "DYN", "DYN_PLUS", "DYN_HALF")
POLICY_FEATURES = {
    "DYN": {"giveback": None, "fuse": False, "macro": False, "ladder": False},
    "DYN_PLUS": {"giveback": 0.40, "fuse": True, "macro": True, "ladder": True},
    # DYN_HALF: DYN_PLUS ile AYNI kurallar, yalnız +1R'de pozisyonun YARISI satılır (kâr kilidi daha erken/büyük; kalan yarı moonbag + iz sürücü).
    # Karşı-olgusal yarışta DYN_PLUS ile eşleştirilmiş kıyaslanır; öğrenme yöneticisi anlamlı iyiyse canlı politika olur.
    "DYN_HALF": {"giveback": 0.40, "fuse": True, "macro": True, "ladder": True, "ladder_frac": 0.5},
}
LADDER_R, LADDER_FRAC = 1.0, 1.0 / 3.0
FUSE_AT_T, FUSE_MAX_P, FUSE_RISK_KEEP = 0.25, 0.15, 0.5
FUSE_MIN_TIER = 3
MACRO_LOCK_LEVEL = 2
DEFAULT_HOLD_MIN = {"CRYPTO": 240.0, "NASDAQ": 180.0, "BIST": 180.0}


def _f(x: Any) -> Optional[float]:
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def manage(*, entry: float, price: float, peak: float, sl: float, tp: float, init_tp: float, init_sl: float,
           elapsed_min: float, max_hold_min: float, atr_pct_now: Optional[float] = None, atr_pct_entry: Optional[float] = None,
           tape_now: Optional[str] = None, tape_entry: Optional[str] = None, cost_pct: float = 0.4,
           partial_taken: bool = False, giveback: Optional[float] = None, fuse: bool = False,
           macro_level: int = 0, be_min_pct: float = 0.0, time_rules: bool = True) -> Dict[str, Any]:
    """LONG pozisyon için yeni (sl, tp). Dönen: {sl, tp, sl_changed, tp_changed, rules, progress, time_frac}.
    time_rules=False (GERÇEK pozisyon, kullanıcı onayı 17 Eki): R3 zaman çürümesi ve R6 başarısız kırılım sigortası çalışmaz;
    bunlar stopu zamanla daraltıp fiilen zaman stopu uyguluyordu ('canlıda zaman aşımıyla kesme yok' doktrini)."""
    out = {"sl": sl, "tp": tp, "sl_changed": False, "tp_changed": False, "rules": [], "progress": None, "time_frac": None}
    if not (entry > 0 and price > 0 and init_tp > entry > init_sl > 0 and max_hold_min > 0):
        return out
    tp_dist, risk = init_tp - entry, entry - init_sl
    peak = max(peak or entry, price, entry)
    p = (peak - entry) / tp_dist
    t = max(0.0, elapsed_min / max_hold_min)
    out["progress"], out["time_frac"] = round(p, 3), round(t, 3)

    atr_now = _f(atr_pct_now) or _f(atr_pct_entry)
    atr_ent = _f(atr_pct_entry) or _f(atr_pct_now)
    atr_abs = price * atr_now / 100.0 if atr_now and atr_now > 0 else None

    # ── SL adayları (yalnız yukarı) ──
    cands: List[tuple] = []
    if p >= P_BE:
        cands.append(("R1_BE_PLUS", entry * (1.0 + (cost_pct + 0.1) / 100.0)))
    if p >= P_TRAIL:
        k = K_TIGHT if p >= P_TIGHT else K_TRAIL
        if tape_now == "RISK_OFF":
            k -= K_RISK_OFF_DELTA
        dist = k * atr_abs if atr_abs else 0.6 * risk          # ATR yoksa giriş risk mesafesinin %60'ı
        cands.append(("R2_CHANDELIER", peak - dist))
    if time_rules and t >= DECAY_START and p < P_STALL:
        frac = min(1.0, (t - DECAY_START) / (1.0 - DECAY_START))
        cand = entry - risk * (1.0 - (1.0 - DECAY_FLOOR) * frac)
        cands.append(("R3_TIME_DECAY", min(cand, price * (1.0 - DECAY_CAP_GAP))))
    if tape_now == "RISK_OFF" and tape_entry != "RISK_OFF" and price <= entry * 1.002 and atr_abs:
        cands.append(("R4_TAPE_TURNED", price - atr_abs))

    if giveback is not None and peak >= entry + LADDER_R * risk:           # R5: zirve >= 1R
        cands.append(("R5_GIVEBACK", entry + (1.0 - giveback) * (peak - entry)))
    if time_rules and fuse and t >= FUSE_AT_T and p < FUSE_MAX_P:                          # R6: hızlı beklenen aday ilerlemedi
        cands.append(("R6_FAILED_BREAKOUT", entry - FUSE_RISK_KEEP * risk))
    if macro_level >= MACRO_LOCK_LEVEL and price > entry * (1.0 + cost_pct / 100.0):   # R7: makro şok penceresinde kârı kilitle
        lock = price - (atr_abs if atr_abs else price * 0.01)
        cands.append(("R7_MACRO_LOCK", max(entry * (1.0 + (cost_pct + 0.1) / 100.0), lock)))

    if be_min_pct and (peak / entry - 1.0) * 100.0 < be_min_pct:
        cands = [(nm, v) for nm, v in cands if v < entry]          # taban aşılmadan SL giriş seviyesine/üstüne çıkmaz

    new_sl, fired = sl, []
    for name, v in cands:
        v = min(v, price * (1.0 - MIN_GAP))                      # fiyata yapışık stop yok
        if v > new_sl * (1.0 + CHANGE_EPS):
            new_sl = v
            fired.append(name)
    if new_sl > sl * (1.0 + CHANGE_EPS):
        out["sl"], out["sl_changed"] = new_sl, True
        out["rules"] += fired

    # ── TP (moonbag alındıysa dokunma) ──
    if not partial_taken:
        new_tp = tp
        ratio = (atr_now / atr_ent) if (atr_now and atr_ent) else None
        if ratio and ratio > VOL_UP and p < 0.5 and tape_now != "RISK_OFF":
            ext = entry + tp_dist * min(TP_EXT_CAP, ratio)
            if ext > new_tp:
                new_tp = ext
                out["rules"].append("T1_EXTEND")
        if p >= 0.5 and (tape_now == "RISK_OFF" or t >= 0.8):
            cut = entry + 0.8 * tp_dist
            if cut < new_tp:
                new_tp = cut
                out["rules"].append("T2_TIGHTEN")
        if ratio and ratio < VOL_DOWN and t >= 0.4 and p < 0.5:
            cut = entry + tp_dist * max(TP_FLOOR_SCALE, ratio)
            if cut < new_tp:
                new_tp = cut
                out["rules"].append("T3_VOL_COLLAPSE")
        # Hedef maliyeti aşan asgari kârın altına inmez. Fiyatın ÜSTÜNE zorlanmaz: fiyat hedefi aşmış/yakalamışsa hedef tetiklenmeli
        # (T2 bilinçli olarak 'bozulan koşulda kârı al' demektir; tabanı fiyata bağlamak hedefin hiç vurulmamasına yol açıyordu).
        new_tp = max(new_tp, entry * (1.0 + (cost_pct + 0.3) / 100.0))
        if abs(new_tp - tp) > tp * CHANGE_EPS:
            out["tp"], out["tp_changed"] = new_tp, True
    return out


def be_floor(symbol: str, market: str, entry: float, atr_value: float = 0.0) -> float:
    """Varlığın başa-baş tabanı (%): asset_intelligence profili (kripto >= %2, yüksek betada daha fazla, oynaklıkla artar).
    Profil alınamazsa kripto %2, hisse 0 (kural yalnız kripto için kesin)."""
    try:
        from services.risk_engine.asset_intelligence import asset_intelligence_engine
        return float(asset_intelligence_engine.get_asset_profile(symbol=symbol, market=market, entry_price=entry,
                                                                 atr_value=atr_value or 0.0).min_be_profit_pct)
    except Exception:
        return 2.0 if str(market).upper() == "CRYPTO" else 0.0


def ladder_due(entry: float, init_sl: float, price: float, rung_done: bool, frac: float = LADDER_FRAC) -> float:
    """+1R'de satılacak pozisyon oranı (yoksa 0.0). Kademe bir kez uygulanır. frac: politikaya göre oran (DYN_HALF: 0.5)."""
    if rung_done or not (entry > init_sl > 0) or price <= 0:
        return 0.0
    return frac if price >= entry + LADDER_R * (entry - init_sl) else 0.0


def macro_level() -> int:
    """Makro radar savunma seviyesi (0-3); radar yoksa/hata varsa 0."""
    try:
        from services.engine.macro_event_radar import macro_event_radar
        return int(macro_event_radar.get_defense()["level"])
    except Exception:
        return 0


def tick_context(symbol: str, tick: Optional[Dict[str, Any]], now: Optional[float] = None) -> Dict[str, Any]:
    """Pozisyon yöneticisine canlı girdiler: güncel ATR% (tick) + piyasa yönü, rölatif güç, katalizör (router köprüsü). Yoksa None."""
    ctx: Dict[str, Any] = {"atr_pct_now": None, "tape_now": None, "rs_now": None, "catalyst": None}
    if tick:
        a = _f(tick.get("atr_pct"))
        ctx["atr_pct_now"] = a if a and a > 0 else None
    try:
        from services.engine.rank_bridge import get_row
        row = get_row(symbol, max_age=300.0, now=now)
        if row:
            ctx["tape_now"] = row.get("tape")
            ctx["rs_now"] = _f(row.get("rs_4h"))
            ctx["catalyst"] = row.get("catalyst")
    except Exception:
        pass
    return ctx
