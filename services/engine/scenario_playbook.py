"""
SENARYO OYUN KİTABI — rejime göre DEFANS / BEKLE / ATAK kararını tek yerde veren komutan (kâğıt ve gerçek için ortak)
==================================================================================================================
Rejim motoru ham etiketi her ~60 sn'de yeniden hesaplar; tek başına kullanılırsa testerede atak/defans arasında savrulur.
Bu modül ham rejimi ONAYLANMIŞ bir senaryoya çevirir ve her senaryonun "oyununu" (kaç koz sahada, ne kadar nakit, gerçek para
kapısı, açık pozisyon savunması) belirler. Rejim matrisi (skor barajı, TP/SL, sermaye çarpanı) AYNEN kalır; bu katman onun
vermediği kararları ekler.

Mantık ilkeleri
  1. Nakit en büyük güçtür: zayıf rejimde kotanın çoğu BOŞ bırakılır; nakit tabanı aşılınca yeni giriş yok.
  2. Asimetri: DEFANSA ANINDA geçilir (tek okuma), ATAĞA ancak art arda onaylı okumalarla çıkılır (yanlış atak > kaçan fırsat zararı).
     Onay serisinde görülen EN TEMKİNLİ hedef seçilir (BOĞA-MEGA-BOĞA-MEGA serisi BOĞA'ya terfi eder).
  3. Ölü kedi sıçraması kalkanı: çöküşten sonra POST_CRASH_LOCK_S boyunca en fazla TOPARLANMA (kademeli atak); doğrudan boğaya atlanmaz.
  4. Çelişkide bekle: rejim konsensüsü DEFANS derken (konsey/Darwin ayı diyor) ham rejim boğa olsa da en fazla YATAY_TESTERE.
  5. Boğada tüm kozlar: BOĞA'da kotanın ~%90'ı, MEGA_BOĞA'da tamamı ve gerçek TR payında kalite bonusu (kullanıcının sert tavanları içinde).
  6. Defansta kâr korunur: çöküş/ayıda kârdaki pozisyonun stop'u maliyet+pay seviyesine YÜKSELTİLİR (asla düşürülmez, satış emri vermez).

Gerçek Binance TR kuralları (kullanıcı kararı) GEVŞETİLMEZ: bu katman TR girişini yalnız daha da kısıtlar (KAPALI/ELİT) veya
mevcut bölüşüm formülünde kaliteyi artırır (tek varlık %50, tavan 10.000 TL, 5 varlık aynen geçerli).

Karar fonksiyonları (target_for / step / entry_check / profit_locks / tr_posture) SAFTIR; durum dosyası yalnız yükle/kaydet'te.
"""
from __future__ import annotations

import json
import math
import os
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

STATE_PATH = "data/scenario_playbook_state.json"
MARKETS = ("CRYPTO", "NASDAQ", "BIST")

READ_GAP_S = 50.0              # onay sayacı için iki okuma arası en az süre (rejim motoru 60 sn'de bir hesaplar)
CONFIRM_READS = 3              # bir üst senaryoya çıkmak için art arda okuma (~3 dk)
CONFIRM_READS_MEGA = 4         # TAM ATAK için daha uzun onay (~4 dk)
POST_CRASH_LOCK_S = 45 * 60    # çöküşten sonra en fazla TOPARLANMA
LEGEND_EXTRA = 3.0             # nakit tabanı BEKLE'de yalnız skor >= baraj + bu kadar ise delinebilir (DEFANS'ta asla)
ELITE_QUALITY = 0.6            # TR 'ELİT' modunda gereken fırsat kalitesi (tr_live_gate.quality_from_score)
PROTECT_MIN_GAIN_PCT = 1.5     # kâr kilidi: pozisyon en az bu kadar kârdaysa
PROTECT_BUFFER_PCT = 0.3       # kâr kilidi: stop = giriş x (1 + gidiş-dönüş maliyeti + bu pay)
SMOOTH_N = 5                   # ham rejim son N örneğin ÇOĞUNLUĞUYLA okunur (eşitlikte temkinli); çöküş yine TEK okumada anında
RAW_SAMPLE_S = 40.0            # yumuşatma penceresine en sık bu aralıkla örnek alınır (rejim motoru ~50-60 sn'de bir hesaplar)
# Neden (canlı ölçüm 2026-10-16 gece, 707 okuma): ham kripto rejimi %63 BULL ama BULL koşularının %44'ü TEK okumalıktı; araya giren tek
# SIDEWAYS okuması hem anında savunma hem atak onay serisinin sıfırlanması demekti -> piyasa çoğunlukla boğadayken senaryo YATAY'da kaldı.

# rank: 0 en temkinli … 5 en saldırgan
SCENARIOS: Dict[str, Dict[str, Any]] = {
    "COKUS_PANIK":   dict(rank=0, posture="DEFANS", slot_frac=0.25, cash_floor=0.85, elite_delta=1.0, tr_live="KAPALI", tr_quality_bonus=0.0,
                          protect_profits=True,
                          doctrine="Nakit kraldır. Yeni giriş neredeyse yok (yalnız elit, kotanın 1/4'ü), gerçek para kapalı, kârdaki pozisyonların stop'u kâra taşınır."),
    "AYI":           dict(rank=1, posture="DEFANS", slot_frac=0.375, cash_floor=0.70, elite_delta=0.5, tr_live="KAPALI", tr_quality_bonus=0.0,
                          protect_profits=True,
                          doctrine="Savunma. Kotanın en fazla ~%40'ı, sermayenin %70'i nakitte; gerçek para kapalı; kâr kilitlenir."),
    "YATAY_TESTERE": dict(rank=2, posture="BEKLE", slot_frac=0.5, cash_floor=0.50, elite_delta=0.0, tr_live="ELIT", tr_quality_bonus=0.0,
                          protect_profits=False,
                          doctrine="Bekle ve seç. Testere iki yönü de keser: kotanın yarısı, yarı nakit (skor barajını rejim matrisi zaten yükseltir); gerçek para yalnız elit fırsata."),
    "TOPARLANMA":    dict(rank=3, posture="KADEMELI_ATAK", slot_frac=0.5, cash_floor=0.45, elite_delta=0.0, tr_live="ELIT", tr_quality_bonus=0.0,
                          protect_profits=False,
                          doctrine="Kademeli atak. Dipten dönüş teyitsiz: küçük ilk lokmalar (rejim matrisi x0.7), kotanın yarısı; gerçek para yalnız elit."),
    "BOGA":          dict(rank=4, posture="ATAK", slot_frac=0.875, cash_floor=0.20, elite_delta=0.0, tr_live="ACIK", tr_quality_bonus=0.0,
                          protect_profits=False,
                          doctrine="Atak. Kotanın ~%90'ı sahada, %20 nakit yedek; gerçek para politikası tam açık."),
    "MEGA_BOGA":     dict(rank=5, posture="TAM_ATAK", slot_frac=1.0, cash_floor=0.05, elite_delta=0.0, tr_live="ACIK", tr_quality_bonus=0.2,
                          protect_profits=False,
                          doctrine="Tüm kozlar sahada. Kota tam, nakit yalnız %5 yedek; gerçek TR payı kalite bonusuyla büyür (tavanlar aynen)."),
}
BY_RANK = {v["rank"]: k for k, v in SCENARIOS.items()}
DEFAULT_SCENARIO = "YATAY_TESTERE"     # bilgi yokken / ilk açılışta: BEKLE (nakit tarafı)

RAW_TO_SCENARIO = {
    "PANIC_CRASH": "COKUS_PANIK", "CRASH": "COKUS_PANIK", "CAPITULATION": "COKUS_PANIK",
    "BEAR": "AYI", "TRENDING_BEAR": "AYI",
    "SIDEWAYS": "YATAY_TESTERE",
    "POST_CRASH_REBOUND": "TOPARLANMA",
    "BULL": "BOGA", "TRENDING_BULL": "BOGA",
    "MEGA_BULL": "MEGA_BOGA", "PARABOLIC_SURF": "MEGA_BOGA",
}


def rank(scenario: str) -> int:
    return int(SCENARIOS.get(scenario, SCENARIOS[DEFAULT_SCENARIO])["rank"])


def params(scenario: str) -> Dict[str, Any]:
    p = dict(SCENARIOS.get(scenario, SCENARIOS[DEFAULT_SCENARIO]))
    p["scenario"] = scenario if scenario in SCENARIOS else DEFAULT_SCENARIO
    return p


def target_for(raw_regime: Optional[str], consensus_stance: Optional[str] = None) -> Tuple[str, str]:
    """Ham rejim + konsensüs -> hedef senaryo (saf). Dönen: (senaryo, neden)."""
    raw = str(raw_regime or "").upper()
    tgt = RAW_TO_SCENARIO.get(raw, DEFAULT_SCENARIO)
    why = f"ham rejim {raw or '?'}"
    if str(consensus_stance or "").upper() == "DEFANS" and rank(tgt) > rank("YATAY_TESTERE"):
        tgt = "YATAY_TESTERE"
        why += " ama konsensüs DEFANS (konsey/Darwin ayı diyor) -> çelişkide BEKLE"
    return tgt, why


def new_state(now: float, scenario: str = DEFAULT_SCENARIO) -> Dict[str, Any]:
    return {"scenario": scenario, "since": now, "streak": 0, "streak_min_rank": None, "last_read": 0.0,
            "crash_ts": now if scenario == "COKUS_PANIK" else 0.0, "raw": None, "why": "başlangıç (BEKLE)", "history": [], "recent": []}


def smoothed_raw(recent: List[List[Any]], raw_now: Optional[str]) -> Optional[str]:
    """Son SMOOTH_N örneğin çoğunluk rejimi (saf). Eşitlikte en temkinli (senaryo rütbesi en düşük). Anlık okuma çöküş ise o (anında)."""
    if raw_now and RAW_TO_SCENARIO.get(str(raw_now).upper()) == "COKUS_PANIK":
        return raw_now
    labels = [str(r[1]).upper() for r in recent[-SMOOTH_N:] if r and r[1]]
    if not labels:
        return raw_now
    counts: Dict[str, int] = {}
    for x in labels:
        counts[x] = counts.get(x, 0) + 1
    top = max(counts.values())
    tied = [x for x, c in counts.items() if c == top]
    return min(tied, key=lambda x: rank(RAW_TO_SCENARIO.get(x, DEFAULT_SCENARIO)))


def step(state: Optional[Dict[str, Any]], raw_regime: Optional[str], consensus_stance: Optional[str], now: float) -> Tuple[Dict[str, Any], Optional[str]]:
    """Tek okuma (saf): yeni durum ve (değiştiyse) önceki senaryo. Defansa anında, atağa onaylı geçiş."""
    st = dict(state or new_state(now))
    st["history"] = list(st.get("history") or [])
    rec = [list(r) for r in (st.get("recent") or [])]
    if raw_regime and (not rec or now - float(rec[-1][0]) >= RAW_SAMPLE_S):
        rec = (rec + [[round(now, 1), str(raw_regime).upper()]])[-SMOOTH_N:]
    st["recent"] = rec
    cur = st.get("scenario") if st.get("scenario") in SCENARIOS else DEFAULT_SCENARIO
    smooth = smoothed_raw(rec, raw_regime)
    tgt, why = target_for(smooth, consensus_stance)
    if smooth and raw_regime and str(smooth).upper() != str(raw_regime).upper():
        why += f" (son {len(rec)} okumanın çoğunluğu; anlık okuma {str(raw_regime).upper()})"
    # ölü kedi sıçraması kalkanı: çöküşten sonra kilit süresince en fazla TOPARLANMA
    crash_ts = float(st.get("crash_ts") or 0.0)
    if crash_ts and now - crash_ts < POST_CRASH_LOCK_S and rank(tgt) > rank("TOPARLANMA"):
        tgt = "TOPARLANMA"
        why += f" | çöküş kilidi ({int((POST_CRASH_LOCK_S - (now - crash_ts)) / 60)} dk kaldı) -> en fazla kademeli atak"
    st["raw"] = str(raw_regime or "")
    prev = None
    if rank(tgt) < rank(cur):                                   # DEFANS: anında
        prev, st["scenario"], st["since"], st["why"] = cur, tgt, now, why + " -> anında savunma"
        st["streak"], st["streak_min_rank"] = 0, None
    elif rank(tgt) == rank(cur):
        st["streak"], st["streak_min_rank"] = 0, None
        st["why"] = why
    else:                                                       # ATAK: onay serisi (okumalar arası en az READ_GAP_S)
        if now - float(st.get("last_read") or 0.0) < READ_GAP_S:
            return st, None
        st["streak"] = int(st.get("streak") or 0) + 1
        smr = st.get("streak_min_rank")
        st["streak_min_rank"] = rank(tgt) if smr is None else min(int(smr), rank(tgt))
        promote = BY_RANK[int(st["streak_min_rank"])]
        need = CONFIRM_READS_MEGA if promote == "MEGA_BOGA" else CONFIRM_READS
        if st["streak"] >= need:
            prev, st["scenario"], st["since"] = cur, promote, now
            st["why"] = why + f" -> {st['streak']} okuma onaylı yükseliş"
            st["streak"], st["streak_min_rank"] = 0, None
        else:
            st["why"] = why + f" -> {tgt} için onay bekleniyor ({st['streak']}/{need}); şimdilik {cur}"
    st["last_read"] = now
    if st["scenario"] == "COKUS_PANIK":
        st["crash_ts"] = now                                    # çöküş sürdükçe kilit tazelenir
    if prev:
        st["history"] = (st["history"] + [{"ts": round(now), "from": prev, "to": st["scenario"], "why": st["why"]}])[-20:]
    return st, prev


def slot_cap(scenario: str, quota: int) -> int:
    """Senaryonun izin verdiği eşzamanlı pozisyon (kotanın oranı, yarım yukarı yuvarlanır)."""
    q = max(0, int(quota))
    return min(q, int(math.floor(q * float(params(scenario)["slot_frac"]) + 0.5)))


def entry_check(scenario: str, *, open_count: int, quota: int, invested: float, budget: float,
                score: float, required_score: float) -> Tuple[bool, str]:
    """Yeni giriş bu senaryoda oynanır mı? (saf) — kota oranı, elit skor, nakit tabanı."""
    p = params(scenario)
    cap = slot_cap(scenario, quota)
    if open_count >= cap:
        return False, f"{p['scenario']}/{p['posture']}: kota {open_count}/{cap} (tam kota {quota}) — kalan yuvalar nakitte"
    # Skor kontrolü YALNIZ ek elit cezası olan senaryolarda: diğerlerinde baraj kararı mevcut akışındır (kâğıt şeridin -2 gevşetmesi,
    # VCP vb. yollar barajın altını bilerek kabul eder; burada tam barajı yeniden dayatmak gizli bir ikinci kapı olurdu).
    need = float(required_score) + float(p["elite_delta"])
    if float(p["elite_delta"]) > 0 and float(score) < need:
        return False, f"{p['scenario']}/{p['posture']}: yalnız elit giriş (skor {score:.1f} < {need:.1f})"
    if budget and budget > 0:
        used = max(0.0, float(invested)) / float(budget)
        max_used = 1.0 - float(p["cash_floor"])
        if used >= max_used:
            legend = p["posture"] not in ("DEFANS",) and float(score) >= float(required_score) + LEGEND_EXTRA
            if not legend:
                return False, f"{p['scenario']}/{p['posture']}: nakit tabanı %{p['cash_floor'] * 100:.0f} (kullanılan %{used * 100:.0f})"
    return True, "OK"


def tr_posture(scenario: str) -> Tuple[str, float]:
    """Gerçek Binance TR kapısı için (mod, kalite bonusu): ACIK / ELIT / KAPALI."""
    p = params(scenario)
    return str(p["tr_live"]), float(p["tr_quality_bonus"])


def profit_locks(positions: Iterable[Any], market: str, cost_pct: float,
                 min_gain_pct: float = PROTECT_MIN_GAIN_PCT, buffer_pct: float = PROTECT_BUFFER_PCT) -> List[Tuple[Any, float]]:
    """Defans senaryosunda stop'u kâra taşınacak pozisyonlar (saf): [(pozisyon, yeni_stop)]. Stop yalnız YÜKSELİR."""
    out = []
    for p in positions:
        if getattr(p, "status", "") != "OPEN" or str(getattr(p, "market", "")).upper() != str(market).upper():
            continue
        e = float(getattr(p, "entry_price", 0.0) or 0.0)
        cur = float(getattr(p, "current_price", 0.0) or 0.0)
        if e <= 0 or cur <= 0 or float(getattr(p, "unrealized_pnl_pct", 0.0) or 0.0) < float(min_gain_pct):
            continue
        lock = round(e * (1.0 + (float(cost_pct) + float(buffer_pct)) / 100.0), 8)
        if lock >= cur:                                         # fiyat kilidin üstünde değilse anında stop olur: dokunma
            continue
        if lock > float(getattr(p, "stop_loss_price", 0.0) or 0.0):
            out.append((p, lock))
    return out


# ── Durumlu sarmalayıcı (canlı) ───────────────────────────────────────────────────────────────────────────
class ScenarioPlaybook:
    def __init__(self, path: str = STATE_PATH):
        self.path = path
        self.state: Dict[str, Dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        try:
            if os.path.exists(self.path):
                with open(self.path, "r", encoding="utf-8") as f:
                    data = json.load(f) or {}
                self.state = {k: v for k, v in data.items() if k in MARKETS and isinstance(v, dict)}
        except Exception:
            self.state = {}

    def _save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.state, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except Exception:
            pass

    def update(self, raw_by_market: Dict[str, Any], stance_by_market: Dict[str, Any], now: Optional[float] = None) -> List[Dict[str, Any]]:
        """Her piyasa için bir okuma; değişen senaryoları döndürür [{market, from, to, why, doctrine}]."""
        now = time.time() if now is None else now
        changes = []
        for mk in MARKETS:
            st, prev = step(self.state.get(mk), raw_by_market.get(mk), stance_by_market.get(mk), now)
            self.state[mk] = st
            if prev:
                changes.append({"market": mk, "from": prev, "to": st["scenario"], "why": st["why"],
                                "doctrine": SCENARIOS[st["scenario"]]["doctrine"]})
        self._save()
        return changes

    def scenario(self, market: str) -> str:
        sc = (self.state.get(str(market).upper()) or {}).get("scenario")
        return sc if sc in SCENARIOS else DEFAULT_SCENARIO

    def get(self, market: str) -> Dict[str, Any]:
        return params(self.scenario(market))

    def tr_mode(self, market: str = "CRYPTO") -> Tuple[str, float]:
        return tr_posture(self.scenario(market))

    def snapshot(self) -> Dict[str, Any]:
        out = {}
        for mk in MARKETS:
            st = self.state.get(mk) or {}
            p = self.get(mk)
            out[mk] = {"scenario": p["scenario"], "posture": p["posture"], "doctrine": p["doctrine"], "slot_frac": p["slot_frac"],
                       "cash_floor": p["cash_floor"], "tr_live": p["tr_live"], "raw": st.get("raw"), "why": st.get("why"),
                       "since": st.get("since"), "pending": st.get("streak", 0), "history": (st.get("history") or [])[-5:]}
        return out


scenario_playbook = ScenarioPlaybook()
