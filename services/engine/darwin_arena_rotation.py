"""
DARWIN ARENA ROTASYONU — 2 saatlik Canlı Podyum + 30 dk ekstra dalgalar + sürekli kendi kendine yarış
======================================================================================================

Mevcut parçaların üzerine kurulur (paralel sistem DEĞİL):
  * Gölge arena girişi : LiveTradeManager.open_shadow_position (reason içinde "DARWIN" -> kota bypass)
  * TP/SL              : services.risk_engine.levels.finalize_levels (tek TP/SL hattı)
  * Rejim / duruş      : autonomous_council.current_state (active_regime / active_stance)
  * Genler             : data/darwin_genetics.json (DarwinTournamentEngine ile ORTAK dosya)

Döngü (TSİ duvar saatine hizalı):
  * Çift saat başı (00,02,04...)  -> ROTATION : canlı podyum, 4 Kripto / 4 NASDAQ / 2 BIST (toplam <= 10)
  * Her :30 ve tek saat :00       -> EXTRA    : listedeki DİĞER (açık olmayan) ilk 4/4/2 ekstra dalga
  * Her dalga: SS (yapısal anlık görüntü JSON, Pillow varsa PNG de), dinamik TP/SL, iz sürücü simülasyonu
  * Her seçim <= 120 dk izlenir; TP / iz sürücü stop / SL / zaman aşımı ile sonuçlanır
  * Doğruluk: grup, sıra kutusu (rank), dalga türü ve evren-ortalamasına göre ALFA olarak ölçülür
  * Evrim: yeterli örnek birikince gen çarpanları + dış sinyal ağırlıkları küçük adımlarla evrilir

+2 geliştirme:
  (1) ALFA kıyası: seçimin getirisi, aynı pencerede AYNI piyasanın evren ortalamasından çıkarılır
      (yükselen piyasada "doğru tespit" yanılsamasını engeller).
  (2) Uyarlanabilir kısma: grubun son 12 sonuçta isabeti <%30 ise ekstra dalga kotası yarıya iner;
      konsey DEFENSE duruşundaysa/çöküş rejimindeki kriptoda ekstra dalga en fazla 2 varlıkla sınırlanır.

+3 geliştirme (erken-teşhis / "nerede, nasıl, neden hata yapıyorum"):
  (1) İVME KAPISI: giriş anında 1s/4s/24s değişimi limiti aşan varlık seçilmez (fair_rank.accel_reasons; günlük % tek başına yanıltıcıydı).
  (2) GİRİŞ BAĞLAMI: her seçim ctx (1s/4s/24s değişim, RSI, hacim, CMF) ile kaydedilir -> kayıp/kazanç ivme kovasına göre ayrıştırılır.
  (3) TIER-1 KEŞİF SLOTU ("erken kazı"): router yalnız tier>=2'yi podyuma alır, dolayısıyla tier-1'in patlama kaçırıp kaçırmadığı HİÇ
      ölçülemezdi (seçim yanlılığı). Grup başına en fazla PROBE_QUOTA slot, mikro kanıtı güçlü + ivmelenmemiş tier-1 adaya ayrılır
      (ana seçimin son sırasından alınır, toplam kota sabit); probe/ana karnesi ayrı tutulur.
  (4) KAÇIRILAN PATLAMA DENETİMİ: her dalganın evreni 2 sa sonra taranır; patlayanlar (STRK/CRV gibi) için o anki tier/faz/ivme/RSI/hacim
      kaydedilir -> "patlamadan önce hangi rütbedeydi, neden seçilmedi, seçilebilir miydi (ivmelenmemişti)" sorusunun veri cevabı.

+4 geliştirme (early_signal.py kanıtları + kayıp otopsisi):
  (5) Router satırının piyasa yönü / rölatif güç / sıkışma / katalizör alanları her seçimde (feat) ve her dalga evreninde kaydedilir;
      kaçırılan patlamalar bu alanlarla da ayrıştırılır (calibration_hint: eşikler veriyle ayarlanır).
  (6) Çıkış planı: router'ın ATR'den türettiği TP (plan) arena hedefi olur (düz aday için sabit büyük hedef yok).
  (7) KAYIP OTOPSİSİ: her kaybeden seçim nedenlerle etiketlenir (LATE_ENTRY / TAPE_DOWN / NO_CATALYST / NO_SQUEEZE / GAVE_BACK /
      NEVER_WORKED / TIMEOUT_FLAT) -> accuracy_report.loss_causes: "neden zarar ediyorum" sorusunun sayısal cevabı.

+5 geliştirme (DİNAMİK ÇIKIŞ): izlenen her seçim, canlı pozisyonlarla AYNI saf kuralla (risk_engine/dynamic_exit.py) yönetilir:
  başa-baş+, şandelye izi, zaman çürümesi, piyasa bozulması (SL yalnız sıkılaşır) ve oynaklığa göre TP daraltma/genişletme.
  Hangi kuralın tetiklendiği `dx_rules` olarak kaydedilir; accuracy_report.exit_rules kural bazında kâr/isabeti gösterir.

+6 geliştirme (ÖĞRENME DÜZENEĞİ — hiçbir şey elle tetiklenmez, hepsi dalga/izleme/denetim döngüsünün içinde otomatik çalışır):
  (8) ÇIKIŞ POLİTİKASI YARIŞI: her seçim AYNI fiyat yolunda FIXED / TRAIL / DYN / DYN_PLUS (+ probe için DYN_PLUS_SCALE) politikalarıyla
      sanal yürütülür (risk_engine/exit_policies.py); eşleştirilmiş farklar learning_governor'a gider, canlı politika OTOMATİK seçilir.
  (9) SIRALAYICI YARIŞI: her dalganın evreni 2 sa sonra, router sırası ile alternatif sıralayıcılar (RS, sıkışma, mikro, katalizör-önce, rastgele)
      aynı havuzda yarıştırılır; eşleştirilmiş alfa farkı (ranker_report) rs_weight'i otomatik ayarlar.

Dış sinyaller (X / sosyal / haber / makro / ML): AĞ ERİŞİMİ YOKTUR. Sinyal sağlayıcıları iki yolla bağlanır:
  - register_signal_provider(name, fn(symbol, market, tick) -> [-1, 1])
  - data/external_signals.json  (herhangi bir haber/X toplayıcı iş yazar; 3 saatten eskiyse yok sayılır)
    {"BTCUSDT": {"x": 0.4, "news": -0.2}, "_macro": {"macro": -0.3}}
"""
from __future__ import annotations

import json
import os
import statistics
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from core.logger import logger
from services.engine import fair_rank as _fr
from services.risk_engine import exit_policies as XP


def bridge_row(sym: str):
    """Router sıralama köprüsünden taze satır (yoksa/bayatsa None)."""
    try:
        from services.engine.rank_bridge import get_row
        return get_row(sym)
    except Exception:
        return None

TRT = timezone(timedelta(hours=3))

# --- Kurallar -----------------------------------------------------------------------------------
QUOTA = {"CRYPTO": 4, "NASDAQ": 4, "BIST": 2}          # grup başına dalga kotası
TOTAL_MAX = 10                                          # dalga başına toplam elit varlık
MAX_TRACK_SECONDS = 7200                                # 2 saat
MAX_CONCURRENT_OPEN = 40                                # sonsuz büyümeye karşı güvenlik tavanı
# EXTRA (30 dk) dalgalarda elit 4/4/2'ye EK keşif slotları (kullanıcı kararı: gölge/test modunda varlık sınırı yüksek, örnek zenginliği).
# Elit çekirdek DEĞİŞMEZ (rütbe 1-4/1-2 karşılaştırılabilir kalır); keşif rütbeleri (5+) pick["explore"]=True ile işaretlenir,
# böylece "ilk 4 mü, sonraki 4 mü?" ölçülebilir. Grubun son isabeti zayıfsa keşif kapanır; savunma/çöküş/makro şokta kapanır.
EXPLORE_SLOTS = {"CRYPTO": 4, "NASDAQ": 4, "BIST": 2}
EXPLORE_MIN_HIT = 0.30                                  # grubun son 12 kapanış isabeti bunun altındaysa keşif yok
EXPLORE_FULL_HIT = 0.45                                 # bunun üstünde (veya kanıt yokken) tam keşif; arası yarım
REENTRY_COOLDOWN_S = 1800                               # kaybeden sembol 30 dk tekrar seçilmez
EVOLVE_MIN_SAMPLES = 16
EVOLVE_WINDOW = 600                                    # çok günlük pencere (kanıt kapısı >=3 gün ister); eskiden 60 satır
EVIDENCE_MIN_CLUSTERS, EVIDENCE_MIN_DAYS = 30, 3       # proje kanıt kuralı: sembol-gün kümesi >=30 ve >=3 gün
GENE_STEP = 0.04
GENE_MIN, GENE_MAX = 0.4, 2.5
# DOLDURMA (kullanıcı kararı 2026-10-16): gölge arena TEST alanıdır; elit+keşif seçimi gölge kotasını (shadow_quota_*) doldurmuyorsa
# grubun SIRADAKİ en iyi adayları (router'da podyum-dışı ama geç kalınmamış tier>=1 dahil) boş yuvalara alınır -> her piyasa/rejimde
# daha çok örnek. Dalga başına sınırlı (girişler zamana yayılır). fill=True işaretlidir: elit isabetine/evrime KATILMAZ, ayrı raporlanır.
FLASH_PER_WAVE = {"CRYPTO": 3, "NASDAQ": 0, "BIST": 0}   # 18 Eki: FLASH adaylarına garantili gölge yuvası (flash_lane; ayrı etiketle ölçülür, öğrenmeyi/elit karneyi etkilemez)
FILL_MIN_RUNWAY = 1.0     # önünde < %1 gerçek yol: doldurmaya alınmaz
FILL_ROOM_PREF = 3.0      # >= %3 yol: doldurmada önce (geç-kalma kapısıyla aynı eşik)
FILL_PER_WAVE = {"CRYPTO": 8, "NASDAQ": 8, "BIST": 3}   # 18 Eki: gölge "bi tık gevşek" (6->8; yalnız gölge, gerçek para yok; fill_vs_elite ile ölçülür)


def _evidence_tags(symbol: str) -> Dict[str, bool]:
    """Kanıtı en az olan havuz katmanları: ince likidite ($2M-$5M, denetimli) ve sıçrama yuvası. Doldurma (fill) bunları önce alır;
    öğrenme/evrim zaten fill'i dışlar, yani bu öncelik kâr kapılarını ve elit karneyi etkilemez, yalnız n>=30 kanıtını hızlandırır."""
    try:
        from services.data_ingestion.asset_universe_manager import asset_universe_manager as _aum
        k = "BINANCE:" + str(symbol).upper()
        return {"thin": k in _aum.thin_members, "surge_slot": k in set(getattr(_aum, "surge_slots", []) or [])}
    except Exception:
        return {"thin": False, "surge_slot": False}
PROBE_QUOTA = {"CRYPTO": 1, "NASDAQ": 1, "BIST": 0}   # tier-1 keşif slotu (BIST: kesit küçük, MTF kanıtı güvenilir değil -> yok)
PROBE_PHASES = ("NEUTRAL", "PULLBACK")                 # tier-1 içinde yalnız nötr/geri çekilme; LATE/TRAP/PANIC probe olamaz
PROBE_MICRO_MIN = 0.35                                 # mikro katman yüzdeliği (-1..+1) tetik yoksa asgari (TAHMİN; probe karnesiyle ayarlanır)
PUMP_RET = {"CRYPTO": 5.0, "NASDAQ": 3.0, "BIST": 3.0}  # 2 sa içinde "patlama" sayılan getiri %
PUMP_REL_MIN = 0.5                                     # ve evren medyanının en az bu oranı üstünde (piyasa geneli yükselişi patlama sayılmaz)
AUDIT_AFTER_S = MAX_TRACK_SECONDS
AUDIT_MAX_AGE_S = 4 * 3600                             # bot uzun süre kapalıysa karşılaştırma anlamsız: denetimsiz atılır
PUMP_PER_GROUP = 12
PUMPS_KEEP = 500
RACES_KEEP = 600
RANKERS = ("ROUTER", "RS", "SQUEEZE", "MICRO", "CATALYST_FIRST", "RANDOM")
RANK_TOP = {"CRYPTO": 4, "NASDAQ": 4, "BIST": 2}
STALE_TICK_S = 600
STALE_TICK_CRYPTO_S = 60                                # kripto girişinde tik en fazla bu kadar eski (23 Eki: LUMIA -%15 bayat girişten/geç dolumdan şüphelendi); canlı matris ~6 sn yaşında
SL_GAP_CAP_PCT = 1.0                                    # gözlenen tik stoptan bu kadar fazla aşağıdaysa dolum stop - bu kadar (stop-market kayması); ham boşluk gap_raw_pct'te saklanır
# Açılış ısınma kapısı: matris yenileyici ilk yayını >=40 sn sonra yapar; köprü boşken dalga atılırsa arena momentum ödüllü yedek yola düşer.
BOOT_MIN_S = 180                                        # açılıştan sonra en az bu kadar izle (tick/XR/kalıcılık serisi dolsun)
BOOT_MAX_WAIT_S = 900                                   # köprü hâlâ boşsa bundan sonra eski davranışla devam (döngü kilitlenmez)
CLOSED_KEEP = 600
SS_KEEP = 200
WICK_WATCH_S = 7200                                     # SL ile kapanan seçim çıkıştan sonra bu kadar izlenir (stop fitile mi yakalandı?)
WICK_KEEP = 400

GENE_OF_COMPONENT = {
    "vol": "vol_weight_mult",
    "xr": "xr_weight_mult",
    "cmf": "cmf_weight_mult",
    "fomo": "fomo_penalty_mult",
    "defier": "bearish_defier_weight_mult",
}
BULL_REGIMES = ("BULL", "MEGA_BULL", "TRENDING_BULL", "MEGA_BULL_PARABOLIC")
CRASH_REGIMES = ("PANIC_CRASH", "CRASH", "CAPITULATION")

# İşlem görmeyen endeks/gösterge sembolleri: gölge arenaya girmez (VIX, XU100 gibi)
INDEX_SYMBOLS = {"VIX", "VXX_IDX", "XU100", "XU030", "XU050", "XBANK", "SPX", "NDX", "DJI", "DXY", "US10Y", "TNX",
                 "SPY", "QQQ", "DIA", "IWM", "USDOLLAR", "BIST100", "BTC.D", "ETH.D", "USDT.D"}

_DEFAULT_ATR = {"CRYPTO": 1.6, "NASDAQ": 1.0, "BIST": 1.0}
_SL_FLOOR = {"CRYPTO": 1.2, "NASDAQ": 0.8, "BIST": 0.8}
_TP_CAP = {"CRYPTO": 12.0, "NASDAQ": 6.0, "BIST": 6.0}


def _f(v: Any, d: float = 0.0) -> float:
    try:
        x = float(v)
        return x if x == x else d      # NaN koruması
    except (TypeError, ValueError):
        return d


def _opt(v: Any) -> Optional[float]:
    """Eksik değer None kalır (0.0'a çevrilmez): 'ölçülmedi' ile 'sıfır' ayrımı korunur."""
    try:
        x = float(v)
        return round(x, 3) if x == x else None
    except (TypeError, ValueError):
        return None


def entry_context(tick: Dict[str, Any]) -> Dict[str, Optional[float]]:
    """Giriş anı bağlamı: 1s/4s/24s değişim %, RSI, hacim oranı, CMF. Ölçülemeyen alan None."""
    mtf = tick.get("mtf") or {}
    return {"chg_1h": _opt(mtf.get("chg_1h")), "chg_4h": _opt(mtf.get("chg_4h")), "chg_24h": _opt(tick.get("change_pct")),
            "rsi": _opt(tick.get("rsi_mtf", tick.get("rsi"))), "vol": _opt(tick.get("volume_ratio")), "cmf": _opt(tick.get("cmf"))}


def _spread0(symbol: str, group: str) -> Optional[float]:
    """Giriş anı makas (%) ölçümü: yalnız kayıt (gerçek maliyet raporu), seçim/çıkışı etkilemez."""
    if group != "CRYPTO":
        return None
    try:
        from services.data_ingestion.liquidity_tier import spread_of
        return spread_of(symbol)
    except Exception:
        return None


def feat_of(brow: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Router satırından erken-sinyal kanıt alanları (yoksa hepsi None)."""
    b = brow or {}
    return {"tape": b.get("tape"), "rs_4h": _opt(b.get("rs_4h")), "squeeze_pct": _opt(b.get("squeeze_pct")),
            "squeeze_min": _opt(b.get("squeeze_min")), "catalyst": b.get("catalyst"),
            "phase": b.get("momentum_phase"), "runway_real": _opt(b.get("runway_real")), "persist_s": _opt(b.get("persist_s")),
            "entry_ready": b.get("entry_ready"),
            "rchase": bool(b.get("regime_chase")), "rchase_enf": bool(b.get("regime_chase_enf"))}


def shadow_room_from(quota: Dict[str, int], used: Dict[str, int], total_max: int) -> Dict[str, int]:
    """Grup başına boş gölge yuvası; toplam tavanı aşmayacak şekilde oransal kırpılır (saf)."""
    room = {g: max(0, int(quota.get(g, 0)) - int(used.get(g, 0))) for g in quota}
    left = max(0, int(total_max) - sum(int(v) for v in used.values()))
    s = sum(room.values())
    if s > left:
        room = {g: (room[g] * left) // s if s else 0 for g in room}
    return room


def boot_gate(elapsed_s: float, bridge_fresh: bool) -> tuple:
    """Açılıştan sonra ilk dalga atılabilir mi -> (hazır, not). Hazır değilken yalnız açık seçimler izlenir."""
    if elapsed_s < BOOT_MIN_S:
        return False, f"ısınma {int(elapsed_s)}/{BOOT_MIN_S} sn"
    if bridge_fresh:
        return True, "köprü taze"
    if elapsed_s >= BOOT_MAX_WAIT_S:
        return True, f"köprü {BOOT_MAX_WAIT_S} sn'de gelmedi: yedek yolla devam"
    return False, "canlı matris köprüsü bekleniyor"


def _clip(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def group_of(tick: Dict[str, Any]) -> Optional[str]:
    m = str(tick.get("market") or "").upper()
    if m == "CRYPTO":
        return "CRYPTO"
    if m in ("NASDAQ", "US_STOCK", "STOCK", "NYSE"):
        return "NASDAQ"
    if m == "BIST":
        return "BIST"
    return None


def _atomic_write(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _append_jsonl(path: str, rows: List[Dict[str, Any]]) -> None:
    """Salt-ekleme kalıcı kayıt: bellekteki listeler kırpılır (CLOSED_KEEP vb.), bu dosya kırpılmaz — çok günlük analiz buradan yapılır.
    Hata arena hattını durdurmaz."""
    if not rows:
        return
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
    except Exception as e:
        logger.warning(f"[ARENA] salt-ekleme kaydı yazılamadı ({os.path.basename(path)}): {e}")


def _cluster_evidence(pairs: List[tuple], trials: int) -> Dict[str, Any]:
    """KANIT KAPISI. pairs = (x, y, sembol, gün). x medyanından yüksek/düşük iki grubun (sembol-gün kümesi başına ortalama y)
    farkı + Welch t. ok = küme>=30 ve gün>=3 ve |t| >= deneme barajı (trial_bar). Satır t'si değil küme t'si: aynı sembolün aynı
    gündeki satırları bağımsız sayılmaz. 23 Eki 2026 denetimi: eski kural (60 satır medyan bölmesi |fark|>=0,10) rastgele özelliği %68 geçiriyordu."""
    from services.engine import trial_bar as _tb
    out = {"edge": 0.0, "t": None, "clusters": 0, "days": 0, "required_t": _tb.required_t(trials), "ok": False}
    pts = [(float(x), float(y), s, d) for x, y, s, d in pairs if x is not None and y is not None]
    if len(pts) < 8:
        return out
    med = statistics.median(p[0] for p in pts)
    side: Dict[bool, Dict[tuple, List[float]]] = {True: {}, False: {}}
    for x, y, s, d in pts:
        side[x > med].setdefault((s, d), []).append(y)
    hi = [statistics.fmean(v) for v in side[True].values()]
    lo = [statistics.fmean(v) for v in side[False].values()]
    out["clusters"] = len(hi) + len(lo)
    out["days"] = len({p[3] for p in pts})
    if len(hi) < 3 or len(lo) < 3:
        return out
    edge = statistics.fmean(hi) - statistics.fmean(lo)
    se = (statistics.variance(hi) / len(hi) + statistics.variance(lo) / len(lo)) ** 0.5
    t = (edge / se) if se > 1e-12 else (99.0 if edge > 0 else -99.0 if edge < 0 else 0.0)
    out.update(edge=edge, t=round(t, 2))
    out["ok"] = bool(out["clusters"] >= EVIDENCE_MIN_CLUSTERS and out["days"] >= EVIDENCE_MIN_DAYS and abs(t) >= out["required_t"])
    return out


def _pick_key(p: Dict[str, Any]) -> tuple:
    return (str(p.get("symbol") or p.get("id")), int(_f(p.get("opened_ts")) // 86400))


def _read_json(path: str, default: Any) -> Any:
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                return json.load(fh)
    except Exception as e:
        logger.warning(f"[ARENA ROTATION] {path} okunamadı: {e}")
    return default



def _be_floor_safe(symbol, group, entry) -> float:
    """Canlıdaki başa-baş tabanı (dynamic_exit.be_floor); hata olursa kripto %2 / hisse 0."""
    try:
        from services.risk_engine import dynamic_exit as DX
        return DX.be_floor(symbol, group, entry)
    except Exception:
        return 2.0 if str(group).upper() == "CRYPTO" else 0.0

class DarwinArenaRotation:
    def __init__(self, data_dir: Optional[str] = None):
        self._lock = threading.RLock()
        self.data_dir = data_dir or os.path.join(os.getcwd(), "data")
        self.ss_dir = os.path.join(self.data_dir, "darwin_arena_ss")
        self.picks_file = os.path.join(self.data_dir, "darwin_arena_picks.json")
        self.evidence_gate = True              # üretimde HER ZAMAN açık; yalnız bonus/ceza yazım mekanizmasını sahte verilerle sınayan testler kapatır
        self.closed_log = os.path.join(self.data_dir, "darwin_arena_closed.jsonl")
        self.races_log = os.path.join(self.data_dir, "darwin_policy_race_log.jsonl")
        self.pumps_log = os.path.join(self.data_dir, "darwin_missed_pumps_log.jsonl")
        self.state_file = os.path.join(self.data_dir, "darwin_arena_state.json")
        self.genetics_file = os.path.join(self.data_dir, "darwin_genetics.json")
        self.external_file = os.path.join(self.data_dir, "external_signals.json")
        self.weights_file = os.path.join(self.data_dir, "darwin_learned_weights.json")   # market_router okur

        self.providers: Dict[str, Callable[[str, str, Dict[str, Any]], float]] = {}
        # Enjeksiyon noktaları (test + canlı bağlama)
        self.open_shadow_fn: Optional[Callable[..., Any]] = None
        self.market_open_fn: Optional[Callable[[str, str], bool]] = None
        self.regime_fn: Optional[Callable[[], Dict[str, str]]] = None
        self.macro_level_fn: Optional[Callable[[], int]] = None
        # Gölge kotasında grup başına boş yer {grup: n}. None + gerçek gölge fonksiyonu = canlı defterden hesaplanır; test sahtesinde doldurma kapalı.
        self.shadow_room_fn: Optional[Callable[[], Dict[str, int]]] = None
        self.last_fill_pool: Dict[str, List[Dict[str, Any]]] = {"CRYPTO": [], "NASDAQ": [], "BIST": []}
        self.last_flash_pool: Dict[str, List[Dict[str, Any]]] = {"CRYPTO": [], "NASDAQ": [], "BIST": []}
        self.boot_note = ""              # açılış ısınma kapısının son durumu (run_loop yazar)

        store = _read_json(self.picks_file, {})
        self.open_picks: List[Dict[str, Any]] = store.get("open", [])
        self.closed_picks: List[Dict[str, Any]] = store.get("closed", [])
        self.cycle_refs: Dict[str, Dict[str, Dict[str, float]]] = store.get("cycle_refs", {})
        self.cycle_ctx: Dict[str, Dict[str, Any]] = store.get("cycle_ctx", {})      # denetim için dalga evreni bağlamı
        self.pumps_file = os.path.join(self.data_dir, "darwin_missed_pumps.json")
        pm = _read_json(self.pumps_file, {})
        self.races_file = os.path.join(self.data_dir, "darwin_policy_race.json")
        rc = _read_json(self.races_file, {})
        self.race_meta: Dict[str, Dict[str, Any]] = {k: v["meta"] for k, v in rc.get("sims", {}).items()}
        self.races: Dict[str, XP.PolicyRace] = {}
        for k, v in rc.get("sims", {}).items():
            try:
                self.races[k] = XP.PolicyRace.from_dict(v["race"])
            except Exception:
                self.race_meta.pop(k, None)
        self.pol_results: List[Dict[str, Any]] = rc.get("results", [])
        self.pumps: List[Dict[str, Any]] = pm.get("pumps", [])
        self.audits: List[Dict[str, Any]] = pm.get("audits", [])
        st = _read_json(self.state_file, {})
        self.state: Dict[str, Any] = {
            "cycle_seq": 0, "last_slot": "", "last_cycle_ts": 0.0, "last_rotation_ts": 0.0,
            "evolutions": 0, "last_evolved_closed_n": 0, "ext_weights": {}, "reentry": {},
            "last_error": "", "accel_blocked": {},
        }
        self.state.update(st)
        self._register_builtin_providers()

    # ------------------------------------------------------------------ kalıcılık
    def _save(self) -> None:
        with self._lock:
            _atomic_write(self.picks_file, {
                "open": self.open_picks,
                "closed": self.closed_picks[-CLOSED_KEEP:],
                "cycle_refs": self.cycle_refs,
                "cycle_ctx": self.cycle_ctx,
            })
            _atomic_write(self.state_file, self.state)
            _atomic_write(self.pumps_file, {"pumps": self.pumps[-PUMPS_KEEP:], "audits": self.audits[-200:]})
            _atomic_write(self.races_file, {"sims": {k: {"meta": self.race_meta[k], "race": r.to_dict()} for k, r in self.races.items() if k in self.race_meta},
                                            "results": self.pol_results[-RACES_KEEP:]})

    # ------------------------------------------------------------------ genler
    def get_genes(self) -> Dict[str, float]:
        g = _read_json(self.genetics_file, {})
        out = {}
        for gene in GENE_OF_COMPONENT.values():
            out[gene] = _clip(_f(g.get(gene), 1.0), GENE_MIN, GENE_MAX)
        return out

    def _write_genes(self, genes: Dict[str, float], win_rate: float) -> None:
        from services.engine.json_store import update_json

        def _mut(g):
            g.update({k: round(v, 4) for k, v in genes.items()})
            g["total_arena_rounds"] = int(g.get("total_arena_rounds", 0) or 0) + 1
            g["arena_win_rate_pct"] = round(win_rate, 2)
            g["last_mutation_time"] = time.time()

        update_json(self.genetics_file, _mut)

    # ------------------------------------------------------------------ rejim / konsey
    def _regime(self) -> Dict[str, str]:
        if self.regime_fn:
            try:
                return self.regime_fn()
            except Exception:
                pass
        try:
            from services.engine.autonomous_council import autonomous_council
            s = autonomous_council.current_state
            return {"regime": str(s.get("active_regime", "")).upper(), "stance": str(s.get("active_stance", "")).upper()}
        except Exception:
            return {"regime": "", "stance": ""}

    # ------------------------------------------------------------------ dış sinyaller
    def register_signal_provider(self, name: str, fn: Callable[[str, str, Dict[str, Any]], float]) -> None:
        self.providers[name] = fn

    def _register_builtin_providers(self) -> None:
        def oscillator(sym, mkt, t):
            rsi = _f(t.get("rsi_mtf", t.get("rsi")), 50.0)
            if rsi > 75:
                return -0.6
            if rsi < 30:
                return 0.3
            return 0.4 if 45 <= rsi <= 65 else 0.0

        def macro_regime(sym, mkt, t):
            r = self._regime().get("regime", "")
            if any(c in r for c in CRASH_REGIMES):
                return -0.5
            if any(b in r for b in BULL_REGIMES):
                return 0.3
            return 0.0

        def external_file(sym, mkt, t):
            data = self._external()
            row = data.get(sym) or {}
            macro = data.get("_macro") or {}
            vals = [_f(v) for v in list(row.values()) + list(macro.values()) if isinstance(v, (int, float))]
            return _clip(sum(vals) / len(vals), -1, 1) if vals else 0.0

        self.providers.setdefault("oscillator", oscillator)
        self.providers.setdefault("macro_regime", macro_regime)
        self.providers.setdefault("external_file", external_file)

    def _external(self) -> Dict[str, Any]:
        try:
            if not os.path.exists(self.external_file):
                return {}
            if time.time() - os.path.getmtime(self.external_file) > 3 * 3600:
                return {}
            return _read_json(self.external_file, {}) or {}
        except Exception:
            return {}

    def _signals(self, sym: str, mkt: str, tick: Dict[str, Any]) -> Dict[str, float]:
        out = {}
        for name, fn in list(self.providers.items()):
            try:
                out[name] = _clip(_f(fn(sym, mkt, tick)), -1.0, 1.0)
            except Exception as e:
                logger.warning(f"[ARENA SIGNAL] {name} hata: {e}")
        return out

    # ------------------------------------------------------------------ piyasa açık mı (GRUBA göre)
    def _is_open(self, sym: str, group: str) -> bool:
        """Tick'in grubuna göre seans kontrolü. BIST kodu '.IS'siz gelirse doğrulayıcı NASDAQ sanıp 'açık'
        diyebilir; bu yüzden BIST için .IS eklenerek sorulur."""
        if self.market_open_fn:
            try:
                return bool(self.market_open_fn(sym, group))
            except Exception:
                return False
        try:
            from services.risk_engine.market_hours import market_hours_validator as v
            q = sym if (group != "BIST" or sym.endswith(".IS")) else f"{sym}.IS"
            ok, _msg, info = v.is_market_open(q)
            # NASDAQ ön/sonra seansı (alpaca_extended_hours) arena için kapalı sayılır: tick fiyatı o saatlerde donuk geliyor;
            # canlıda 52 seçim NO_MOVEMENT ile yalnız maliyet zararı yazdı, NASDAQ seçimlerinin ~%45'i RTH dışındaydı (2026-10-17 VPS).
            if group == "NASDAQ" and (info or {}).get("session") != "REGULAR":
                return False
            return bool(ok)
        except Exception:
            return True       # doğrulayıcı yoksa tick'teki is_open bayrağına güven

    # ------------------------------------------------------------------ sıralama
    def score_asset(self, tick: Dict[str, Any], genes: Dict[str, float], regime: str,
                    use_momentum: bool = True) -> Dict[str, Any]:
        sym = str(tick.get("symbol") or "")
        mkt = group_of(tick) or "CRYPTO"
        vol = _clip(_f(tick.get("volume_ratio"), 1.0) - 1.0, 0.0, 4.0) * 6.0
        xr = _clip(_f(tick.get("xray_ratio"), 1.0) - 1.0, -0.5, 2.0) * 8.0
        cmf = _clip(_f(tick.get("cmf")), -0.5, 0.5) * 20.0
        chg = _f(tick.get("change_pct"))
        rsi = _f(tick.get("rsi_mtf", tick.get("rsi")), 50.0)
        fomo = -max(0.0, rsi - 75.0) * 0.8
        # Momentum ve 'defier' (düşüş rejiminde change_pct>0 bonusu) YÜKSELMİŞ varlığı ödüllendirir; router köprüsü
        # varken (yükselmemiş adayı öne alan skor zaten conf içinde) ikisi de kapalıdır.
        defier = 5.0 if use_momentum and (any(c in regime for c in CRASH_REGIMES) or "BEAR" in regime) and chg > 0 else 0.0
        mom = _clip(chg, -5.0, 8.0) * 0.8 if use_momentum else 0.0
        conf = _f(tick.get("confidence"), 50.0)
        comps = {"vol": vol, "xr": xr, "cmf": cmf, "fomo": fomo, "defier": defier}
        signed = {k: v * genes[GENE_OF_COMPONENT[k]] for k, v in comps.items()}
        sig = self._signals(sym, mkt, tick)
        w = self.state.get("ext_weights", {})
        ext = _clip(sum(sig[n] * _f(w.get(n), 1.0) for n in sig) * 6.0, -12.0, 12.0)
        score = conf + mom + sum(signed.values()) + ext
        return {"score": round(score, 3), "components": {k: round(v, 4) for k, v in comps.items()},
                "momentum": round(mom, 3), "signals": sig, "ext": round(ext, 3)}

    def rank_assets(self, ticks: Dict[str, Any], exclude: Optional[set] = None) -> Dict[str, List[Dict[str, Any]]]:
        genes = self.get_genes()
        regime = self._regime().get("regime", "")
        exclude = exclude or set()
        now = time.time()
        out: Dict[str, List[Dict[str, Any]]] = {"CRYPTO": [], "NASDAQ": [], "BIST": []}
        fill_pool: Dict[str, List[Dict[str, Any]]] = {"CRYPTO": [], "NASDAQ": [], "BIST": []}
        flash_pool: Dict[str, List[Dict[str, Any]]] = {"CRYPTO": [], "NASDAQ": [], "BIST": []}

        def _to_fill(g_, sym_, t_, ctx_, brow_, late_):
            # Gölge arena TEST alanı: router'da podyum-dışı tier>=1 aday (geç kalınmış dahil, late=True ile EN SONA) doldurmaya girer.
            # Geç kalınmış adayların ölçülmesi 'yüksekten alınmaz' kuralının kendisini sınar (elit karnesine katılmaz).
            if int(brow_.get("tier") or 0) < 1:
                return
            # Önünde gerçek yol kalmamış aday (duvar dibinde / ATR payı tükenmiş) doldurmaya da girmez: anlamsız örnek (AMP vakası: yol %0.66)
            _rr = _opt(brow_.get("runway_real"))
            if _rr is not None and _rr < FILL_MIN_RUNWAY:
                return
            tf = dict(t_)
            tf["confidence"] = min(float(brow_.get("rank_key") or brow_.get("confidence_score") or 50.0), 110.0)
            self._apply_plan(tf, brow_)
            scf = self.score_asset(tf, genes, regime, use_momentum=False)
            scf.update({"tier": int(brow_.get("tier") or 0), "source": "ROUTER_FILL", "late": bool(late_), **_evidence_tags(sym_),
                        "runway_real": _rr, "rank_key": _f(brow_.get("rank_key"), 0.0)})
            fill_pool[g_].append({"symbol": sym_, "group": g_, "tick": tf, "ctx": ctx_, "feat": feat_of(brow_), **scf})
        # Hisse/ETF'in kripto "tokenı" (GOOGLBUSDT, QQQBUSDT...) kripto adayı DEĞİLDİR: gerçek hissenin sembolüyle eşleşen 'B' sonekli taban elenir
        stock_syms = {str(v.get("symbol") or k).upper() for k, v in ticks.items() if isinstance(v, dict) and group_of(v) == "NASDAQ"}
        for key, t in ticks.items():
            if not isinstance(t, dict):
                continue
            g = group_of(t)
            sym = str(t.get("symbol") or key).upper()
            if not g or sym in exclude or _f(t.get("price")) <= 0:
                continue
            if sym.lstrip("^") in INDEX_SYMBOLS or sym.startswith("^"):
                continue                      # endeks/gösterge işlem görmez
            # [R10] Karne kirliliği: stabil/sentetik USD (RLUSD, XUSD...), meme ve TRY kotalı (gerçek Binance TR varlıkları, TL
            # fiyatıyla TP/SL %15-18 gibi saçma seviyeler üretiyordu) arena seçimine girmez.
            try:
                from services.engine.fair_rank import is_toxic_crypto_symbol as _tox
                if g == "CRYPTO" and _tox(sym, "CRYPTO"):
                    continue
            except Exception:
                pass
            if sym.endswith("_TRY") or (g == "CRYPTO" and sym.endswith("TRY")):
                continue
            if g == "CRYPTO" and sym.endswith("USDT"):
                _base = sym[:-4]
                if len(_base) > 2 and _base.endswith("B") and _base[:-1] in stock_syms:
                    continue
            ts = t.get("last_updated_ts")
            if ts and now - _f(ts) > (STALE_TICK_CRYPTO_S if g == "CRYPTO" else STALE_TICK_S):
                continue                      # bayat veri ile seçim yapma
            if t.get("is_open") is False or not self._is_open(sym, g):
                continue                      # kapalı piyasa çöp veri üretir
            ctx = entry_context(t)
            brow = bridge_row(sym)
            # FLASH adayı (flash_lane ortak tanımı): ana podyum/ivme kapılarından BAĞIMSIZ ayrı havuz; garantili gölge yuvası (_select_flash)
            if g == "CRYPTO" and brow is not None and brow.get("is_flash") and brow.get("decision_gate") != "DATA_BLOCKED":
                try:
                    tfl = dict(t)
                    tfl["confidence"] = min(float(brow.get("rank_key") or brow.get("confidence_score") or 50.0), 110.0)
                    self._apply_plan(tfl, brow)
                    scfl = self.score_asset(tfl, genes, regime, use_momentum=False)
                    scfl.update({"tier": int(brow.get("tier") or 0), "source": "FLASH_LANE", "flash": True, "late": bool(brow.get("is_late_fomo")), **_evidence_tags(sym)})
                    flash_pool[g].append({"symbol": sym, "group": g, "tick": tfl, "ctx": ctx, "feat": feat_of(brow), **scfl})
                except Exception:
                    pass
            # DEVAM adayı (router: 'yükselmiş ama bitmemiş'): ivme kapısını router zaten ÖĞRENİLMİŞ genişlikte (cont_limits) uyguladı.
            # Arena burada daha dar (1.0x) limitle tekrar elerse iki karar mercii çelişir (podyumdaki aday arenada hiç seçilmez).
            _cont = bool(brow and brow.get("momentum_phase") == "CONTINUATION" and brow.get("podium_eligible"))
            _cont = _cont or bool(brow and brow.get("late_override") and brow.get("podium_eligible"))   # geç-kalma kapısı: ivme zaten bilinerek alındı
            # Dinamik bant (router ile AYNI ölçek): ivme limitleri varlığın oynaklığı / piyasa yönüyle; kripto alt'ta 4s ivme BTC paritesiyle.
            _bd = (brow or {}).get("band") or {}
            _c4 = ctx["chg_4h"]
            if _bd:
                from services.engine import dynamic_bands as _db
                _c4 = _db.btc_relative_4h(ctx["chg_4h"], sym, g, _bd)
            flags = [] if _cont else _fr.accel_reasons(ctx["chg_1h"], _c4, ctx["chg_24h"], g, scale=float(_bd.get("scale") or 1.0))
            if flags:
                ab = self.state.setdefault("accel_blocked", {})
                ab[g] = int(ab.get(g, 0)) + 1
                if brow is not None:
                    _to_fill(g, sym, t, ctx, brow, True)
                continue                      # zaten ivmelenmiş: "erken tespit" değil, geç kalınmış
            if brow is not None:
                # Canlı matris (router) bu varlığı değerlendirdi: TEK KAYNAK. Podyum-uygun değilse (tier<2, geç kalınmış,
                # veri bloklu) arena ana seçimde almaz -> "yüksekten alınmaz" ilkesi iki yerde farklı uygulanmaz.
                # Tek istisna: ivmelenmemiş + mikro kanıtı güçlü tier-1 aday KEŞİF (probe) adayıdır (ana seçimin yerine geçmez, ayrı ölçülür).
                if not brow.get("podium_eligible"):
                    pk = self._probe_key(brow, g)
                    if pk is None:
                        _to_fill(g, sym, t, ctx, brow, bool(brow.get("is_late_fomo") or brow.get("late_override")))
                        continue
                    t = dict(t)
                    t["confidence"] = min(float(brow.get("rank_key") or brow.get("confidence_score") or 50.0), 110.0)
                    self._apply_plan(t, brow)
                    sc = self.score_asset(t, genes, regime, use_momentum=False)
                    sc.update({"tier": 1, "source": "ROUTER_T1_PROBE", "probe": True, "probe_key": pk})
                    out[g].append({"symbol": sym, "group": g, "tick": t, "ctx": ctx, "feat": feat_of(brow), **sc})
                    continue
                t = dict(t)
                t["confidence"] = min(float(brow.get("rank_key") or brow.get("confidence_score") or 50.0), 110.0)
                if not self._apply_plan(t, brow) and not _f(t.get("hedef_pct")) and _f(brow.get("runway_pct")) > 0:
                    t["hedef_pct"] = _f(brow.get("runway_pct"))
                sc = self.score_asset(t, genes, regime, use_momentum=False)
                sc["tier"] = int(brow.get("tier") or 0)
                sc["source"] = "ROUTER_LATE_GATE" if brow.get("late_override") else "ROUTER"
                sc["late_override"] = bool(brow.get("late_override"))
            else:
                # Köprü bayat/yok (canlı matris hesaplanmıyor): eski skor YÜKSELMİŞ varlığı ödüllendirir (momentum). Gece yarısı bu yolla
                # ZK(+%15), DUSK, PYTH gibi zaten yükselmiş coinler seçildi. İvmelenmiş/aşırı alımlı varlık seçilmez (yalnız yedek yol).
                # Sert düşen (-%1.5 altı) varlık da seçilmez: yedek yol 'düşen bıçağı' tier 2 olarak yarışa sokuyordu.
                if _f(t.get("change_pct")) >= 3.0 or _f(t.get("change_pct")) <= -1.5 or _f(t.get("rsi_mtf", t.get("rsi")), 50.0) >= 65.0:
                    continue
                sc = self.score_asset(t, genes, regime)
                sc["tier"] = 2
                sc["source"] = "ARENA"
            out[g].append({"symbol": sym, "group": g, "tick": t, "ctx": ctx, "feat": feat_of(brow), **sc})
        for g in out:
            out[g].sort(key=lambda r: (r.get("tier", 2), r["probe_key"] if r.get("probe") else r["score"]), reverse=True)
            # Botun merceği (18 Eki, kullanıcı: "cımbızla çekilsin"): önce önünde >= %3 gerçek yolu olan, sonra geç kalınmamış, sonra DYL puanı
            # (rank_key) yüksek olan; kanıtı az katman (ince/sıçrama) ancak bunlardan sonra öncelik alır. (Geç ama yolu olan aday geç-kalma
            # kapısıyla zaten ana seçime girer; doldurmada kalan 'geç' örnekler yolu kısa olanlardır.)
            fill_pool[g].sort(key=lambda r: ((r.get("runway_real") or 0.0) >= FILL_ROOM_PREF, not r.get("late"), r.get("rank_key") or 0.0,
                                             bool(r.get("thin") or r.get("surge_slot")), r["score"]), reverse=True)
        self.last_fill_pool = fill_pool
        for g in flash_pool:
            flash_pool[g].sort(key=lambda r: r["score"], reverse=True)
        self.last_flash_pool = flash_pool
        return out

    @staticmethod
    def _apply_plan(t: Dict[str, Any], brow: Dict[str, Any]) -> bool:
        """Router'ın ATR'den türettiği çıkış planı (TP) arena hedefi olur. Plan yoksa False (eski runway yoluna dönülür)."""
        plan = brow.get("plan") or {}
        if _f(plan.get("tp_pct")) > 0:
            t["hedef_pct"] = _f(plan["tp_pct"])
            t["_plan"] = {"tp_pct": _f(plan["tp_pct"]), "sl_pct": _f(plan.get("sl_pct"))}
            return True
        return False

    @staticmethod
    def _probe_key(brow: Dict[str, Any], group: str) -> Optional[float]:
        """Tier-1 keşif adayı mı? Evet ise sıralama anahtarı (mikro kanıt + bileşik), hayır ise None."""
        if PROBE_QUOTA.get(group, 0) <= 0 or int(brow.get("tier") or 0) != 1:
            return None
        if brow.get("decision_gate") != "ALLOW_ENTRY" or brow.get("momentum_phase") not in PROBE_PHASES or brow.get("is_late_fomo"):
            return None
        mtf = brow.get("mtf") or {}
        trig = mtf.get("trigger") or {}
        micro = (mtf.get("layers") or {}).get("micro")
        if trig.get("xr_exhaustion"):
            return None
        if not (trig.get("muazzam") or (micro is not None and micro >= PROBE_MICRO_MIN)):
            return None
        return round(_f(micro, 0.0) + 0.3 * _f(mtf.get("composite"), 0.5) + (0.25 if trig.get("muazzam") else 0.0), 4)

    @staticmethod
    def _select(ranked: Dict[str, List[Dict[str, Any]]], quota: Dict[str, int]) -> List[Dict[str, Any]]:
        """Grup kotası SABİT: keşif slotları ana seçimin son sıralarından alınır (4/4/2 bozulmaz). Aday yoksa slot ana seçimde kalır."""
        chosen: List[Dict[str, Any]] = []
        for g in ("CRYPTO", "NASDAQ", "BIST"):
            mains = [r for r in ranked[g] if not r.get("probe")]
            probes = [r for r in ranked[g] if r.get("probe")]
            pq = min(PROBE_QUOTA.get(g, 0), max(0, quota[g] - 1), len(probes))
            chosen.extend(mains[:quota[g] - pq] + probes[:pq])
        return chosen

    # ------------------------------------------------------------------ dinamik TP/SL
    def compute_levels(self, tick: Dict[str, Any], group: str) -> Dict[str, float]:
        price = _f(tick.get("price"))
        atr_pct = _f(tick.get("atr_pct"))
        if atr_pct <= 0 and _f(tick.get("atr")) > 0 and price > 0:
            atr_pct = _f(tick.get("atr")) / price * 100.0
        if atr_pct <= 0:
            hi, lo = _f(tick.get("high"), price), _f(tick.get("low"), price)
            rng = (hi - lo) / price * 100.0 if price > 0 and hi > lo else 0.0
            atr_pct = _clip(rng * 0.35, 0.0, 8.0) or _DEFAULT_ATR[group]
        sl = max(atr_pct * 1.5, _SL_FLOOR[group])
        plan = tick.get("_plan") or None
        if plan and _f(plan.get("sl_pct")) > 0:
            sl = _f(plan["sl_pct"])
        tp = _f(tick.get("hedef_pct"))
        tp = _clip(tp, 0.0, _TP_CAP[group]) if tp > 0 else atr_pct * 3.0
        tp = max(tp, sl * 1.8)
        try:
            from services.risk_engine.levels import finalize_levels
            tp, sl, info = finalize_levels(str(tick.get("symbol")), group, price, price * atr_pct / 100.0, tp, sl, plan=plan)
        except Exception as e:
            logger.warning(f"[ARENA LEVELS] finalize_levels kullanılamadı ({e}); ham seviye.")
        tp = min(tp, _TP_CAP[group] * 1.5)
        return {"tp_pct": round(tp, 3), "sl_pct": round(sl, 3), "atr_pct": round(atr_pct, 3),
                "trail_pct": round(max(sl * 0.6, 0.4), 3), "trail_arm_pct": round(tp * 0.5, 3)}

    # ------------------------------------------------------------------ dalga kotası
    def _rolling_hit(self, group: str, n: int = 12) -> Optional[float]:
        rows = [p for p in self.closed_picks if p.get("group") == group and not p.get("fill")][-n:]
        if len(rows) < n:
            return None
        return sum(1 for p in rows if p.get("win")) / len(rows)

    def _explore_quota(self, kind: str) -> Dict[str, int]:
        """EXTRA dalgalarda elit kotaya EK keşif slotları (grup başına). Savunma/çöküş/makro şokta 0; zayıf isabette 0 veya yarım."""
        zero = {g: 0 for g in QUOTA}
        if kind != "EXTRA":
            return zero
        rg = self._regime()
        if rg.get("stance") in ("DEFENSE", "GUARD") or any(c in rg.get("regime", "") for c in CRASH_REGIMES):
            return zero
        if self._macro_level() >= 2:
            return zero
        out = {}
        for g, k in EXPLORE_SLOTS.items():
            hit = self._rolling_hit(g)
            if hit is not None and hit < EXPLORE_MIN_HIT:
                out[g] = 0
            elif hit is None or hit >= EXPLORE_FULL_HIT:
                out[g] = k                              # kanıt yok -> keşfet; isabet iyi -> tam
            else:
                out[g] = max(1, k // 2)
        return out

    @staticmethod
    def _select_explore(ranked: Dict[str, List[Dict[str, Any]]], chosen: List[Dict[str, Any]], explore: Dict[str, int]) -> List[Dict[str, Any]]:
        """Elit seçimin ARDINDAN gelen en iyi adaylar (aynı sıralama, probe hariç); explore=True ile işaretlenir."""
        taken = {r["symbol"] for r in chosen}
        extra: List[Dict[str, Any]] = []
        for g in ("CRYPTO", "NASDAQ", "BIST"):
            need = int(explore.get(g, 0))
            got = 0
            for r in ranked.get(g, []):
                if got >= need:
                    break
                if r["symbol"] in taken or r.get("probe"):
                    continue
                extra.append(dict(r, explore=True))
                taken.add(r["symbol"])
                got += 1
        return extra

    def _shadow_room(self) -> Dict[str, int]:
        """Gölge kotasında grup başına boş yer. Test sahtesi (open_shadow_fn) bağlıyken ve room_fn yoksa 0 (doldurma kapalı)."""
        zero = {g: 0 for g in QUOTA}
        if self.shadow_room_fn is not None:
            try:
                return {g: max(0, int((self.shadow_room_fn() or {}).get(g, 0))) for g in QUOTA}
            except Exception:
                return zero
        if self.open_shadow_fn is not None:
            return zero
        try:
            from core.config import settings
            from services.market_feed.live_stream import live_trade_manager
            quota = {"CRYPTO": int(settings.shadow_quota_crypto), "NASDAQ": int(settings.shadow_quota_nasdaq), "BIST": int(settings.shadow_quota_bist)}
            used = {g: 0 for g in QUOTA}
            for p in list(live_trade_manager.shadow_positions.values()):
                if "SHADOW_OPEN" not in str(p.status):
                    continue
                g = "NASDAQ" if p.market in ("NASDAQ", "US_STOCK", "STOCK") else p.market
                if g in used:
                    used[g] += 1
            return shadow_room_from(quota, used, int(settings.shadow_total_max))
        except Exception:
            return zero

    def _select_fill(self, chosen: List[Dict[str, Any]], room: Dict[str, int]) -> List[Dict[str, Any]]:
        """Elit+keşif SONRASI gölge kotasındaki boş yuvaları grubun sıradaki en iyileriyle doldur (dalga başına FILL_PER_WAVE)."""
        taken = {r["symbol"] for r in chosen}
        extra: List[Dict[str, Any]] = []
        for g in ("CRYPTO", "NASDAQ", "BIST"):
            need = min(int(room.get(g, 0)) - sum(1 for r in chosen if r["group"] == g), FILL_PER_WAVE.get(g, 0))
            for r in self.last_fill_pool.get(g, []):
                if need <= 0:
                    break
                if r["symbol"] in taken:
                    continue
                extra.append(dict(r, explore=True, fill=True))
                taken.add(r["symbol"])
                need -= 1
        return extra

    def _select_flash(self, chosen: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """FLASH yuvası: flash adayları ana seçimde zaten seçildiyse sayılır; eksik kalan yuvalar flash havuzunun en iyileriyle dolar (fill=True: öğrenme dışı)."""
        taken = {r["symbol"] for r in chosen}
        extra: List[Dict[str, Any]] = []
        for g in ("CRYPTO", "NASDAQ", "BIST"):
            need = FLASH_PER_WAVE.get(g, 0) - sum(1 for r in chosen if r["group"] == g and (r.get("flash") or r["symbol"] in {x["symbol"] for x in self.last_flash_pool.get(g, [])}))
            for r in self.last_flash_pool.get(g, []):
                if need <= 0:
                    break
                if r["symbol"] in taken:
                    continue
                extra.append(dict(r, explore=True, fill=True, flash_slot=True))
                taken.add(r["symbol"])
                need -= 1
        return extra

    def _wave_quota(self, kind: str) -> Dict[str, int]:
        q = dict(QUOTA)
        rg = self._regime()
        # Çöküş/savunma kripto tavanı HER dalgada. Eskiden rotasyon muaftı: çöküşte rotasyon kripto seçimleri n=64 (11 döngü),
        # ort. net %-1.0, döngü-kümeli t -2.6 (2026-10-17 VPS; 2 günlük veri, yeni dönemde yeniden sınanmalı).
        if rg.get("stance") in ("DEFENSE", "GUARD") or any(c in rg.get("regime", "") for c in CRASH_REGIMES):
            q["CRYPTO"] = min(q["CRYPTO"], 2)
        if kind != "EXTRA":                            # isabet kısması ve makro haber tavanı yalnız ekstra dalgada (rotasyon podyumu)
            return q
        for g in q:
            hit = self._rolling_hit(g)
            if hit is not None and hit < 0.30:
                q[g] = max(1, q[g] // 2)
        lvl = self._macro_level()
        if lvl >= 2:                                   # makro radar: haber şoku -> ekstra dalga en fazla 2'şer varlık
            q["CRYPTO"], q["NASDAQ"] = min(q["CRYPTO"], 2), min(q["NASDAQ"], 2)
        return q

    def _macro_level(self) -> int:
        if self.macro_level_fn:
            try:
                return int(self.macro_level_fn())
            except Exception:
                return 0
        try:
            from services.engine.macro_event_radar import macro_event_radar
            return int(macro_event_radar.get_defense()["level"])
        except Exception:
            return 0

    # ------------------------------------------------------------------ dalga
    def run_cycle(self, ticks: Dict[str, Any], kind: str = "EXTRA", now: Optional[float] = None, staged: bool = False) -> Dict[str, Any]:
        """staged=True: açılış sonrası ilk dalga -> yalnız elit çekirdek (keşif/doldurma yok); gölge bir anda dolmaz, sonraki dalgalarda genişler."""
        now = now or time.time()
        with self._lock:
            self.track(ticks, now)
            open_syms = {p["symbol"] for p in self.open_picks}
            cool = {s for s, until in self.state.get("reentry", {}).items() if until > now}
            ranked = self.rank_assets(ticks, exclude=open_syms | cool)
            quota = self._wave_quota(kind)
            room = MAX_CONCURRENT_OPEN - len(self.open_picks)
            seq = self.state["cycle_seq"] = int(self.state.get("cycle_seq", 0)) + 1
            stamp = datetime.fromtimestamp(now, TRT)
            cycle_id = f"ARENA-{kind[:3]}-{stamp.strftime('%Y%m%d-%H%M')}-{seq}"

            chosen = self._select(ranked, quota)
            try:        # KONTROL KOLU (gölge ölçüm): öğrenilmiş girdiler çıkarılmış seçim yan yana kaydedilir; seçimi/pozisyonu DEĞİŞTİRMEZ
                from services.engine import darwin_control as _dc
                _dc.record_cycle(self, ranked, list(chosen), quota, cycle_id, kind, now)
            except Exception as _dce:
                logger.warning(f"[DARWİN KONTROL] kayıt atlandı: {_dce}")
            explore = {g: 0 for g in QUOTA} if staged else self._explore_quota(kind)
            chosen += self._select_explore(ranked, chosen, explore)
            # Elit çekirdek ÖNCE (tavan daralırsa keşif slotları düşer, elit değil); aynı sınıfta skora göre
            fill = [] if staged else self._select_fill(chosen, self._shadow_room())
            chosen += fill
            flash_extra = self._select_flash(chosen)
            fill = fill + flash_extra            # tavan hesabında doldurma gibi sayılır
            chosen += flash_extra
            chosen.sort(key=lambda r: (bool(r.get("fill")), bool(r.get("explore")), -r["score"]))
            chosen = chosen[:min(TOTAL_MAX + sum(explore.values()) + len(fill), max(0, room))]
            if not chosen:                       # veri yok / tavan dolu: SS ve seq üretme
                self.state["cycle_seq"] = seq - 1
                return {"cycle_id": cycle_id, "kind": kind, "picks": [], "snapshot": {}, "quota": quota}

            # Alfa kıyası için evren referans fiyatları
            ref: Dict[str, Dict[str, float]] = {"CRYPTO": {}, "NASDAQ": {}, "BIST": {}}
            for key, t in ticks.items():
                if isinstance(t, dict) and group_of(t) and _f(t.get("price")) > 0:
                    ref[group_of(t)][str(t.get("symbol") or key).upper()] = _f(t.get("price"))
            self.cycle_refs[cycle_id] = ref
            self._store_cycle_ctx(cycle_id, ticks, {r_["symbol"] for r_ in chosen}, now)

            btc_t = self._find_tick(ticks, "BTCUSDT")
            btc_px = _f(btc_t.get("price")) if btc_t else 0.0
            rank_in_group: Dict[str, int] = {}
            picks = []
            for r in chosen:
                g, t = r["group"], r["tick"]
                rank_in_group[g] = rank_in_group.get(g, 0) + 1
                lv = self.compute_levels(t, g)
                price = _f(t.get("price"))
                vol_r, xr_r = _f(t.get("volume_ratio"), 1.0), _f(t.get("xray_ratio"), 1.0)
                muazzam = vol_r >= 2.5 and xr_r >= 1.0
                probe = bool(r.get("probe"))
                shadow_ok = self._enter_shadow(r["symbol"], g, price, lv, kind, rank_in_group[g], muazzam, probe, fill=bool(r.get("fill")),
                                               late=bool(r.get("late")))
                pick = {
                    "id": f"{cycle_id}:{r['symbol']}", "cycle_id": cycle_id, "kind": kind,
                    "symbol": r["symbol"], "group": g, "rank": rank_in_group[g],
                    "score": r["score"], "components": r["components"], "signals": r["signals"],
                    "tier": r.get("tier"), "muazzam": muazzam, "probe": probe, "explore": bool(r.get("explore")), "fill": bool(r.get("fill")), "late": bool(r.get("late")),
                    "thin": bool(r.get("thin")), "surge_slot": bool(r.get("surge_slot")), "late_override": bool(r.get("late_override")),
                    "flash": bool(r.get("flash")) or r["symbol"] in {x["symbol"] for x in self.last_flash_pool.get(g, [])}, "flash_slot": bool(r.get("flash_slot")),
                    "ctx": r.get("ctx") or entry_context(t), "feat": r.get("feat") or feat_of(None),
                    "btc_entry": btc_px,
                    "source": r.get("source", "?"), "entry": price, "peak": price, "trough": price,
                    "tp_pct": lv["tp_pct"], "sl_pct": lv["sl_pct"], "tp0": lv["tp_pct"], "sl0": lv["sl_pct"], "atr_pct": lv["atr_pct"],
                    "trail_pct": lv["trail_pct"],
                    "trail_arm_pct": lv["trail_arm_pct"], "stop_pct": -lv["sl_pct"],
                    "opened_ts": now, "shadow_opened": bool(shadow_ok), "council": self._regime(),
                    "tick_age_s": (round(now - _f(t.get("last_updated_ts")), 1) if t and t.get("last_updated_ts") else None),
                    "spread0": _spread0(r["symbol"], g),
                }
                picks.append(pick)
                self._start_race(pick, now)
            self.open_picks.extend(picks)
            if kind == "ROTATION":
                self.state["last_rotation_ts"] = now
            self.state["last_cycle_ts"] = now
            ss = self._snapshot(cycle_id, kind, stamp, picks, ranked, quota)
            self._prune_refs()
            self._save()
        logger.info(f"🏛️ [ARENA {kind}{' AŞAMALI' if staged else ''}] {cycle_id}: {len(picks)} varlık "
                    f"(K:{sum(p['group']=='CRYPTO' for p in picks)} N:{sum(p['group']=='NASDAQ' for p in picks)} "
                    f"B:{sum(p['group']=='BIST' for p in picks)}) | SS: {ss.get('json')}")
        return {"cycle_id": cycle_id, "kind": kind, "picks": picks, "snapshot": ss, "quota": quota, "staged": staged}

    def _start_race(self, pick: Dict[str, Any], now: float) -> None:
        try:
            from core.markets import get_profile
            cost = float(get_profile(pick["group"]).round_trip_cost_pct)
        except Exception:
            cost = 0.4
        race = XP.PolicyRace(pick["entry"], pick["tp_pct"], pick["sl_pct"], pick.get("atr_pct"), pick.get("tier"),
                             (pick.get("feat") or {}).get("tape"), MAX_TRACK_SECONDS / 60.0, cost, probe=bool(pick.get("probe")),
                             be_min_pct=_be_floor_safe(pick["symbol"], pick["group"], pick["entry"]))
        self.races[pick["id"]] = race
        self.race_meta[pick["id"]] = {"sym": pick["symbol"], "t0": now, "group": pick["group"], "probe": bool(pick.get("probe")),
                                      "tier": pick.get("tier"), "kind": pick.get("kind")}

    def _race_step(self, ticks: Dict[str, Any], now: float) -> None:
        """Politika yarışlarını ilerlet; biten (ya da verisiz kalıp zaman aşımına uğrayan) yarışın sonucunu karneye yaz."""
        if not self.races:
            return
        from services.risk_engine import dynamic_exit as DX
        macro = DX.macro_level()
        for pid in list(self.races):
            race, meta = self.races[pid], self.race_meta.get(pid)
            if not meta:
                self.races.pop(pid, None)
                continue
            t = self._find_tick(ticks, meta["sym"])
            px = _f(t.get("price")) if t else 0.0
            elapsed = (now - meta["t0"]) / 60.0
            if px > 0:
                ctx = DX.tick_context(meta["sym"], t, now=now)
                race.step(px, elapsed, ctx, macro_level=macro)
            if race.done or elapsed >= race.hold_min + 30:
                if race.done:
                    self.pol_results.append({"id": pid, "group": meta["group"], "tier": meta.get("tier"), "probe": meta["probe"],
                                             "ts": now, "res": race.results(px or None)})
                    _append_jsonl(self.races_log, self.pol_results[-1:])
                    self.pol_results = self.pol_results[-RACES_KEEP:]
                self.races.pop(pid, None)
                self.race_meta.pop(pid, None)

    def policy_tournament(self) -> Dict[str, Any]:
        """Politika yarışı karnesi: politika başına ortalama net %, isabet, eşleştirilmiş fark (DYN_PLUS'a ve FIXED'e karşı). Küçük örnek = kanıt değil."""
        rows = [r["res"] for r in self.pol_results]
        per = {}
        for name in list(XP.RACE_POLICIES) + [XP.SCALE_POLICY]:
            v = [r[name]["pnl_pct"] for r in rows if name in r]
            per[name] = {"n": len(v), "avg_net_pct": round(statistics.fmean(v), 4) if v else None,
                         "hit_rate_pct": round(100.0 * sum(1 for x in v if x > 0) / len(v), 1) if v else None}
        vs = {a: {"vs_FIXED": XP.paired_stats(rows, a, "FIXED"), "vs_DYN_PLUS": XP.paired_stats(rows, a, "DYN_PLUS")}
              for a in ("TRAIL", "DYN", "DYN_PLUS", "DYN_HALF", XP.GIVEBACK_POLICY, XP.FAST_POLICY)}
        probe_rows = [r["res"] for r in self.pol_results if r.get("probe")]
        return {"n": len(rows), "per_policy": per, "paired": vs,
                "probe_scale_in": XP.paired_stats(probe_rows, XP.SCALE_POLICY, "DYN_PLUS"), "open_races": len(self.races)}

    def _store_cycle_ctx(self, cycle_id: str, ticks: Dict[str, Any], picked: set, now: float) -> None:
        """Dalga anındaki TÜM evrenin bağlamı (fiyat, rütbe, faz, ivme, RSI...) — 2 sa sonra kaçırılan patlama denetimi için."""
        rows: Dict[str, list] = {}
        for key, t in ticks.items():
            g = group_of(t) if isinstance(t, dict) else None
            px = _f(t.get("price")) if g else 0.0
            if not g or px <= 0:
                continue
            sym = str(t.get("symbol") or key).upper()
            br = bridge_row(sym) or {}
            c = entry_context(t)
            f = feat_of(br)
            rows[sym] = [px, g, br.get("tier"), br.get("momentum_phase"), c["chg_1h"], c["chg_4h"], c["chg_24h"], c["rsi"], c["vol"], c["cmf"],
                         f["tape"], f["rs_4h"], f["squeeze_pct"], f["catalyst"],
                         _opt(br.get("rank_key")), _opt(((br.get("mtf") or {}).get("layers") or {}).get("micro")),
                         _opt((br.get("mtf") or {}).get("composite"))]
        self.cycle_ctx[cycle_id] = {"ts": now, "picked": sorted(picked), "rows": rows}

    def _enter_shadow(self, symbol, group, price, lv, kind, rank, muazzam, probe=False, fill=False, late=False) -> bool:
        try:
            fn = self.open_shadow_fn
            if fn is None:
                from services.market_feed.live_stream import live_trade_manager
                fn = live_trade_manager.open_shadow_position
            reason = f"DARWIN_ARENA_{kind}_R{rank}{'_MUAZZAM' if muazzam else ''}{'_T1PROBE' if probe else ''}{'_FILL' if fill else ''}{'_LATE' if late else ''}"
            res = fn(symbol, side="BUY", tp_pct=lv["tp_pct"], sl_pct=lv["sl_pct"],
                     entry_price_override=price, reason=reason, market=group, bypass_quota=True)
            return res is not None
        except Exception as e:
            logger.warning(f"[ARENA SHADOW] {symbol} gölgeye alınamadı: {e}")
            return False

    # ------------------------------------------------------------------ SS (yapısal anlık görüntü)
    def _snapshot(self, cycle_id, kind, stamp, picks, ranked, quota) -> Dict[str, Any]:
        doc = {
            "cycle_id": cycle_id, "kind": kind, "time_trt": stamp.strftime("%Y-%m-%d %H:%M:%S"),
            "council": self._regime(), "quota": quota,
            "podium": [{k: p[k] for k in ("group", "rank", "symbol", "score", "entry", "tp_pct", "sl_pct",
                                          "trail_pct", "muazzam", "probe", "shadow_opened")} for p in picks],
            "next_in_line": {g: [{"symbol": r["symbol"], "score": r["score"]} for r in ranked[g][quota[g]:quota[g] + 3]]
                             for g in ranked},
        }
        res: Dict[str, Any] = {"json": None, "png": None}
        try:
            os.makedirs(self.ss_dir, exist_ok=True)
            base = os.path.join(self.ss_dir, f"ss_{stamp.strftime('%Y%m%d_%H%M%S')}_{kind}")
            _atomic_write(base + ".json", doc)
            res["json"] = base + ".json"
            res["png"] = self._render_png(base + ".png", doc)
            files = sorted(f for f in os.listdir(self.ss_dir))
            for old in files[:-SS_KEEP]:
                try:
                    os.unlink(os.path.join(self.ss_dir, old))
                except OSError:
                    pass
        except Exception as e:
            logger.warning(f"[ARENA SS] kaydedilemedi: {e}")
        return res

    def _render_png(self, path: str, doc: Dict[str, Any]) -> Optional[str]:
        try:
            from PIL import Image, ImageDraw     # opsiyonel bağımlılık
        except Exception:
            return None
        try:
            rows = doc["podium"]
            h = 70 + 26 * (len(rows) + 1)
            img = Image.new("RGB", (760, h), (14, 18, 28))
            d = ImageDraw.Draw(img)
            d.text((12, 10), f"DARWIN CANLI PODYUM  {doc['kind']}  {doc['time_trt']} TSI", fill=(240, 240, 240))
            d.text((12, 30), f"Konsey: {doc['council'].get('regime')} / {doc['council'].get('stance')}", fill=(160, 170, 190))
            y = 60
            for r in rows:
                d.text((12, y), f"{r['group']:<7} #{r['rank']}  {r['symbol']:<14} skor {r['score']:>7.2f}  "
                                f"giris {r['entry']:<12} TP %{r['tp_pct']}  SL %{r['sl_pct']}"
                                f"{'  *MUAZZAM*' if r['muazzam'] else ''}", fill=(120, 230, 150))
                y += 26
            img.save(path)
            return path
        except Exception as e:
            logger.warning(f"[ARENA SS PNG] {e}")
            return None

    # ------------------------------------------------------------------ izleme (iz sürücü simülasyonu)
    def track(self, ticks: Dict[str, Any], now: Optional[float] = None) -> List[Dict[str, Any]]:
        now = now or time.time()
        done: List[Dict[str, Any]] = []
        with self._lock:
            audited = self._audit_cycles(ticks, now)
            self._race_step(ticks, now)
            wick_changed = self._wick_step(ticks, now)
            still = []
            for p in self.open_picks:
                t = self._find_tick(ticks, p["symbol"])
                px = _f(t.get("price")) if t else 0.0
                age = now - p["opened_ts"]
                outcome = None
                if px > 0:
                    e = p["entry"]
                    p["peak"], p["trough"] = max(p["peak"], px), min(p["trough"], px)
                    pnl = (px / e - 1.0) * 100.0
                    peak_pnl = (p["peak"] / e - 1.0) * 100.0
                    # zaman damgalı yol kaydı: erken takip kapısı ve ufuk sınaması için (mfe_5/15/30 = ilk N dk içindeki en yüksek getiri)
                    amin = age / 60.0
                    for w in (5, 15, 30):
                        if amin <= w:
                            p[f"mfe_{w}"] = round(max(p.get(f"mfe_{w}", pnl), pnl), 3)
                            # konsey 24 Eki (S2): erken takip kapısı ancak N. dakikadaki ÇIKIŞ fiyatıyla sınanabilir -> pnl_N = ilk N dk'daki
                            # son gözlenen getiri (o anda çıkılsaydı), mae_N = ilk N dk'nın en kötüsü (N'den önce stop olur muydu).
                            # Maliyetsiz ve kırpılmamış tik; işlem N'den önce kapandıysa (pnl_t_N < N) analizde kapanış net'i kullanılmalı.
                            p[f"pnl_{w}"] = round(pnl, 3)
                            p[f"pnl_t_{w}"] = round(amin, 1)
                            p[f"mae_{w}"] = round(min(p.get(f"mae_{w}", pnl), pnl), 3)
                    if px >= p["peak"]:
                        p["t_mfe_min"] = round(amin, 1)
                    if px <= p["trough"]:
                        p["t_mae_min"] = round(amin, 1)
                    self._dynamic_step(p, t, px, now)
                    if peak_pnl >= p["trail_arm_pct"]:               # iz sürücü kurulur
                        _bm = _f(p.get("be_min") if p.get("be_min") is not None else p.setdefault("be_min", _be_floor_safe(p["symbol"], p["group"], e)), 0.0)
                        if peak_pnl >= _bm:                          # taban görüldü: stop kâra (>= +0.1) çekilebilir
                            p["stop_pct"] = max(p["stop_pct"], peak_pnl - p["trail_pct"], 0.1)
                        else:                                        # '+%2 görmeden başabaş yok': yalnız girişin altında sıkılaşır
                            p["stop_pct"] = max(p["stop_pct"], min(peak_pnl - p["trail_pct"], -0.05))
                    if pnl >= p["tp_pct"]:
                        outcome = "TP"
                    elif pnl <= p["stop_pct"]:
                        outcome = "TRAIL_STOP" if p["stop_pct"] > 0 else "SL"
                    elif age >= MAX_TRACK_SECONDS:
                        outcome = "TIMEOUT"
                elif age >= MAX_TRACK_SECONDS + 1800:
                    outcome = "NO_DATA"                              # fiyat hiç gelmedi: öğrenmeye katma
                if outcome:
                    done.append(self._close(p, px, outcome, ticks, now))
                else:
                    still.append(p)
            self.open_picks = still
            if (audited or self.races or wick_changed) and not done:
                self._save()
            if done:
                self.closed_picks.extend(done)
                _append_jsonl(self.closed_log, done)
                self.closed_picks = self.closed_picks[-CLOSED_KEEP:]
                self._maybe_evolve()
                self._export_learned_weights(now)
                self._prune_refs()
                self._save()
        return done

    # ------------------------------------------------------------------ kaçırılan patlama denetimi
    def _audit_cycles(self, ticks: Dict[str, Any], now: float) -> int:
        """2 saati dolan dalganın evrenini tarar; patlayanları (getiri >= PUMP_RET ve evren medyanından belirgin üstte) kaydeder."""
        n = 0
        for cid, meta in list(self.cycle_ctx.items()):
            age = now - float(meta.get("ts", 0))
            if age < AUDIT_AFTER_S:
                continue
            del self.cycle_ctx[cid]
            if age > AUDIT_MAX_AGE_S:
                continue
            n += 1
            picked = set(meta.get("picked", []))
            rets: Dict[str, Dict[str, float]] = {"CRYPTO": {}, "NASDAQ": {}, "BIST": {}}
            for sym, row in meta.get("rows", {}).items():
                t = self._find_tick(ticks, sym)
                px = _f(t.get("price")) if t else 0.0
                if px > 0 and row[0] > 0 and row[1] in rets:
                    rets[row[1]][sym] = (px / row[0] - 1.0) * 100.0
            summary = {"cycle_id": cid, "ts": now, "groups": {}}
            for g, rr in rets.items():
                if len(rr) < 8:
                    continue
                med = statistics.median(rr.values())
                thr = PUMP_RET[g]
                pumpers = sorted(((r, s_) for s_, r in rr.items() if r >= thr and r - med >= thr * PUMP_REL_MIN), reverse=True)[:PUMP_PER_GROUP]
                caught = 0
                for r, sym in pumpers:
                    row = meta["rows"][sym]
                    flags = _fr.accel_reasons(row[4], row[5], row[6], g)
                    was_picked = sym in picked
                    caught += 1 if was_picked else 0
                    self.pumps.append({
                        "cycle_id": cid, "symbol": sym, "group": g, "ret_pct": round(r, 2), "universe_med_pct": round(med, 2),
                        "picked": was_picked, "tier": row[2], "phase": row[3], "already_moving": bool(flags),
                        "chg_1h": row[4], "chg_4h": row[5], "chg_24h": row[6], "rsi": row[7], "vol": row[8], "cmf": row[9],
                        "tape": row[10] if len(row) > 10 else None, "rs_4h": row[11] if len(row) > 11 else None,
                        "squeeze_pct": row[12] if len(row) > 12 else None, "catalyst": row[13] if len(row) > 13 else None,
                    })
                    _append_jsonl(self.pumps_log, self.pumps[-1:])
                summary["groups"][g] = {"universe": len(rr), "median_pct": round(med, 2), "pumpers": len(pumpers), "caught": caught}
            self._ranker_race(meta, rets, cid)
            self.audits.append(summary)
            self.pumps = self.pumps[-PUMPS_KEEP:]
            self.audits = self.audits[-200:]
        return n

    # ------------------------------------------------------------------ sıralayıcı yarışı
    @staticmethod
    def _ranker_keys(row: list, cid: str, sym: str) -> Dict[str, Optional[float]]:
        """Yüksek = önde. Alanı ölçülemeyen sıralayıcı o varlığı havuzdan DIŞLAR (None). RANDOM: deterministik karma (taban çizgisi)."""
        g = lambda i: row[i] if len(row) > i else None
        import zlib
        return {"ROUTER": g(14), "RS": g(11), "SQUEEZE": (None if g(12) is None else -g(12)), "MICRO": g(15),
                "CATALYST_FIRST": (None if g(13) is None or g(14) is None else (1000.0 if g(13) else 0.0) + g(14)),
                "RANDOM": float(zlib.crc32(f"{cid}|{sym}".encode()) % 100000)}

    def _ranker_race(self, meta: Dict[str, Any], rets: Dict[str, Dict[str, float]], cid: str) -> None:
        """AYNI havuzda (router'ın puanladığı, ivmelenmemiş, getirisi ölçülmüş) router sırası ile alternatif sıralayıcıların ilk-N getirisini kıyasla.
        Skor: top-N ortalama getiri - havuz ortalaması (alfa). Eşleştirilmiş fark ROUTER'a göre tutulur.
        Havuz eskiden rütbe>=2 idi: canlıda dalga başına 0-6 varlık (eşik 8) -> 100 dalgada n=1, yarış fiilen ölüydü (2026-10-17 VPS ölçümü)."""
        race = self.state.setdefault("ranker_race", {})
        for g, rr in rets.items():
            pool = []
            for sym, row in meta.get("rows", {}).items():
                if row[1] != g or sym not in rr or len(row) <= 14 or row[14] is None:
                    continue
                if _fr.accel_reasons(row[4], row[5], row[6], g):
                    continue
                pool.append((sym, row))
            n_top = RANK_TOP.get(g, 4)
            if len(pool) < max(8, 2 * n_top):
                continue
            if sum(1 for s_, _ in pool if abs(rr[s_]) < 1e-9) * 2 > len(pool):
                continue                      # piyasa kapalıydı (fiyatlar donuk): sıralayıcı kıyası anlamsız
            base = statistics.fmean(rr[s_] for s_, _ in pool)
            alpha: Dict[str, float] = {}
            for name in RANKERS:
                keyed = []
                for s_, row in pool:
                    k = self._ranker_keys(row, cid, s_)[name]
                    if k is not None:
                        keyed.append((k, s_))
                if len(keyed) < max(8, 2 * n_top):
                    continue
                keyed.sort(reverse=True)
                alpha[name] = statistics.fmean(rr[s_] for _, s_ in keyed[:n_top]) - base
            if "ROUTER" not in alpha:
                continue
            for name, a in alpha.items():
                c = race.setdefault(name, {"n": 0, "sum": 0.0, "sq": 0.0, "dn": 0, "dsum": 0.0, "dsq": 0.0})
                c["n"] += 1; c["sum"] += a; c["sq"] += a * a
                d = a - alpha["ROUTER"]
                c["dn"] += 1; c["dsum"] += d; c["dsq"] += d * d

    def ranker_report(self) -> Dict[str, Any]:
        """Sıralayıcı yarışı: ortalama alfa (%) ve ROUTER'a göre eşleştirilmiş fark (+t). Her ölçüm bir (dalga x grup) denetimidir."""
        out = {}
        for name, c in (self.state.get("ranker_race") or {}).items():
            n = int(c.get("n", 0))
            dn = int(c.get("dn", 0))
            t = None
            if dn >= 3:
                m = c["dsum"] / dn
                var = (c["dsq"] - dn * m * m) / (dn - 1)
                t = round(m / ((var / dn) ** 0.5), 3) if var > 0 else None
            out[name] = {"n": n, "avg_alpha_pct": round(c["sum"] / n, 4) if n else None,
                         "vs_ROUTER_mean": round(c["dsum"] / dn, 4) if dn else None, "vs_ROUTER_t": t}
        return out

    def early_detection_report(self) -> Dict[str, Any]:
        """Erken-teşhis karnesi: patlamaların kaçı yakalandı; kaçırılanlar patlamadan önce hangi rütbedeydi; ne kadarı HÂLÂ ivmelenmemişti
        (= gerçekten yakalanabilirdi); patlayanların ön-durum özellik medyanları. Örnek az ise sonuç 'yetersiz kanıt' sayılmalı."""
        pumps = list(self.pumps)
        if not pumps:
            return {"n": 0, "note": "henüz denetlenmiş dalga yok (ilk denetim ilk dalgadan 2 sa sonra)"}

        def med(rows, k):
            v = [r[k] for r in rows if r.get(k) is not None]
            return round(statistics.median(v), 2) if len(v) >= 3 else None
        catchable = [p for p in pumps if not p["already_moving"]]
        by_tier: Dict[str, int] = {}
        for p in catchable:
            by_tier[str(p.get("tier"))] = by_tier.get(str(p.get("tier")), 0) + 1
        return {
            "n": len(pumps), "audits": len(self.audits),
            "capture_rate_pct": round(100.0 * sum(1 for p in pumps if p["picked"]) / len(pumps), 1),
            "already_moving_pct": round(100.0 * (len(pumps) - len(catchable)) / len(pumps), 1),
            "catchable_n": len(catchable),
            "catchable_capture_pct": round(100.0 * sum(1 for p in catchable if p["picked"]) / len(catchable), 1) if catchable else None,
            "catchable_by_pre_tier": by_tier,      # 1/0/-1/None = rütbe eşiğinin (>=2) altında kalıp kaçırılanlar -> tier kapısı nerede yanılıyor
            "pre_pump_medians": {k: med(catchable, k) for k in ("chg_1h", "chg_4h", "chg_24h", "rsi", "vol", "cmf", "rs_4h", "squeeze_pct")},
            "catalyst_share_pct": self._share(catchable, "catalyst"),
            "calibration_hint": self._calibration_hint(catchable),
            "by_group": {g: {"pumps": sum(1 for p in pumps if p["group"] == g), "caught": sum(1 for p in pumps if p["group"] == g and p["picked"])}
                         for g in QUOTA},
        }

    @staticmethod
    def _share(rows: List[Dict[str, Any]], key: str) -> Optional[float]:
        v = [r[key] for r in rows if r.get(key) is not None]
        return round(100.0 * sum(1 for x in v if x) / len(v), 1) if len(v) >= 5 else None

    @staticmethod
    def _calibration_hint(catchable: List[Dict[str, Any]]) -> List[str]:
        """Patlayan (ve ivmelenmemiş) varlıkların ön-durumundan eşik önerisi. n < 20 ise YETERSİZ KANIT (öneri üretilmez)."""
        if len(catchable) < 20:
            return [f"yetersiz kanıt (yakalanabilir patlama {len(catchable)} < 20): eşikleri değiştirmeyin"]
        out = []
        sq = [p["squeeze_pct"] for p in catchable if p.get("squeeze_pct") is not None]
        if len(sq) >= 15:
            m = statistics.median(sq)
            out.append(f"patlayanların sıkışma yüzdeliği medyanı {m:.2f}: SQ_PCT_OK/SQ_XSEC_OK (0.30/0.25) "
                       f"{'gevşetilebilir' if m > 0.35 else 'uygun görünüyor'}")
        tp = [p for p in catchable if p.get("tier") is not None]
        low = sum(1 for p in tp if (p["tier"] or 0) < 2)
        if tp:
            out.append(f"yakalanabilir patlamaların %{100 * low // len(tp)}'i rütbe<2 iken (podyum dışı) patladı: tier-1 probe kriterleri "
                       f"{'gevşetilebilir' if low / len(tp) > 0.6 else 'korunabilir'}")
        rs = [p["rs_4h"] for p in catchable if p.get("rs_4h") is not None]
        if len(rs) >= 15:
            out.append(f"patlayanların 4s rölatif gücü medyanı {statistics.median(rs):+.2f}% (RS_MIN_RISK_OFF=0.5 ile kıyaslayın)")
        return out

    # ------------------------------------------------------------------ Darwin -> canlı matris geri besleme
    def _export_learned_weights(self, now: Optional[float] = None, window_s: float = 6 * 3600,
                                min_n: int = 3, throttle_s: float = 600.0) -> bool:
        """Son 6 saatin KANITLANMIŞ sonuçlarından sembol bazlı küçük bonus/ceza yazar
        (data/darwin_learned_weights.json — daha önce hiçbir yerde yazılmıyordu, okuyucu hep 0 dönüyordu).
        Sınırlar: bonus +2..+4, ceza -3..-6, süreli (6 sa); router ayrıca [-8,+5] ile kırpar."""
        now = now or time.time()
        if now - float(self.state.get("last_weights_export", 0.0)) < throttle_s:
            return False
        rows = [p for p in self.closed_picks if p.get("learn", True) and not p.get("flash_slot") and now - float(p.get("closed_ts", 0)) <= window_s]
        by: Dict[str, List[Dict[str, Any]]] = {}
        for p in rows:
            by.setdefault(str(p["symbol"]).upper(), []).append(p)
        winners, toxic = {}, {}
        # KANIT KAPISI: sembolün dünkü sonucu bugünkünü öngörüyor mu? (23 Eki: kayıp ertesi güne taşınmıyor r=-0,03, kara liste t=+3,15 TERS)
        # Kapı geçmezse boş doküman yazılır: eski bonus/cezalar da kalmaz.
        if self.evidence_gate and not self._symbol_persistence()["ok"]:
            by = {}
        for sym, rs in by.items():
            if len(rs) < min_n:
                continue
            hit = sum(1 for r in rs if r.get("win")) / len(rs)
            al = [r["alpha_pct"] for r in rs if r.get("alpha_pct") is not None]
            avg_alpha = statistics.fmean(al) if al else statistics.fmean([r.get("net_pct", 0.0) for r in rs])
            scale = min(1.0, (len(rs) - min_n) / 5.0)
            if hit >= 0.67 and avg_alpha > 0:
                winners[sym] = {"score_bonus": round(2.0 + 2.0 * scale, 2), "expires_at": now + window_s,
                                "n": len(rs), "hit": round(hit, 2)}
            elif hit <= 0.25 and avg_alpha < 0:
                toxic[sym] = {"score_penalty": -round(3.0 + 3.0 * scale, 2), "expires_at": now + window_s,
                              "n": len(rs), "hit": round(hit, 2)}
        old = _read_json(self.weights_file, {}) or {}
        doc = {"updated_ts": now, "proven_winners": winners, "penalized_symbols": toxic,
               "regime_group_adaptations": old.get("regime_group_adaptations", {})}
        try:
            _atomic_write(self.weights_file, doc)
            self.state["last_weights_export"] = now
            return True
        except Exception as e:
            logger.warning(f"[ARENA WEIGHTS] yazılamadı: {e}")
            return False

    def _symbol_persistence(self) -> Dict[str, Any]:
        """x = sembolün önceki günkü küme ortalaması, y = ertesi günkü; çok günlü kayıttan (kırpılmamış jsonl varsa) okunur."""
        rows = [p for p in self.closed_picks if p.get("learn", True) and not p.get("flash_slot")]
        try:
            if os.path.exists(self.closed_log):
                with open(self.closed_log, "r", encoding="utf-8") as fh:
                    rows = [r for r in (json.loads(x) for x in fh if x.strip()) if r.get("learn", True) and not r.get("flash_slot")]
        except Exception:
            pass
        cl: Dict[tuple, List[float]] = {}
        for p in rows:
            v = p.get("alpha_pct") if p.get("alpha_pct") is not None else p.get("net_pct")
            if v is not None:
                cl.setdefault(_pick_key(p), []).append(float(v))
        mean = {k: statistics.fmean(v) for k, v in cl.items()}
        pairs = []
        for (s, d), y in mean.items():
            prev = [mean[(s, dd)] for dd in range(d - 1, d - 4, -1) if (s, dd) in mean]
            if prev:
                pairs.append((prev[0], y, s, d))
        return _cluster_evidence(pairs, 2)

    def _dynamic_step(self, p: Dict[str, Any], tick: Dict[str, Any], px: float, now: float) -> None:
        """Canlı pozisyonla AYNI dinamik çıkış kuralı (SL yalnız sıkılaşır; TP uyarlanır). Girdi yoksa kural atlanır."""
        try:
            from services.risk_engine import dynamic_exit as DX
            if not DX.ENABLED:
                return
            e = p["entry"]
            ctx = DX.tick_context(p["symbol"], tick, now=now)
            if not p.get("dx_tape0"):
                p["dx_tape0"] = ctx["tape_now"] or "UNKNOWN"
            tp0, sl0 = _f(p.get("tp0")) or p["tp_pct"], _f(p.get("sl0")) or p["sl_pct"]
            try:
                from core.markets import get_profile
                cost = float(get_profile(p["group"]).round_trip_cost_pct)
            except Exception:
                cost = 0.4
            res = DX.manage(entry=e, price=px, peak=p["peak"], sl=e * (1.0 + p["stop_pct"] / 100.0), tp=e * (1.0 + p["tp_pct"] / 100.0),
                            init_tp=e * (1.0 + tp0 / 100.0), init_sl=e * (1.0 - sl0 / 100.0), elapsed_min=(now - p["opened_ts"]) / 60.0,
                            max_hold_min=MAX_TRACK_SECONDS / 60.0, atr_pct_now=ctx["atr_pct_now"], atr_pct_entry=_f(p.get("atr_pct")) or None,
                            tape_now=ctx["tape_now"], tape_entry=p["dx_tape0"], cost_pct=cost,
                            be_min_pct=p.setdefault("be_min", DX.be_floor(p["symbol"], p["group"], e)))
            if res["sl_changed"]:
                p["stop_pct"] = max(p["stop_pct"], (res["sl"] / e - 1.0) * 100.0)
            if res["tp_changed"]:
                p["tp_pct"] = (res["tp"] / e - 1.0) * 100.0
            if res["rules"]:
                p["dx_n"] = int(p.get("dx_n", 0)) + 1
                seen = p.setdefault("dx_rules", [])
                for r_ in res["rules"]:
                    if r_ not in seen:
                        seen.append(r_)
        except Exception as ex:
            logger.debug(f"[ARENA DYNAMIC] {p.get('symbol')}: {ex}")

    @staticmethod
    def _find_tick(ticks: Dict[str, Any], symbol: str) -> Optional[Dict[str, Any]]:
        t = ticks.get(symbol)
        if isinstance(t, dict):
            return t
        for k, v in ticks.items():
            if isinstance(v, dict) and str(v.get("symbol") or k).upper() == symbol:
                return v
        return None

    def _close(self, p, px, outcome, ticks, now) -> Dict[str, Any]:
        from core.markets import get_profile
        e = p["entry"]
        # kesinti sonrası ilk tikte kapanan bayat seçim (ör. 210 sa) öğrenmeye girmez (konsey R3-K3)
        _stale = outcome != "NO_DATA" and now - _f(p.get("opened_ts"), now) > MAX_TRACK_SECONDS + 1800
        pnl = ((px / e - 1.0) * 100.0) if px > 0 else 0.0
        gap_raw = None
        if outcome == "SL" and px > 0:
            floor = _f(p.get("stop_pct"), -_f(p.get("sl_pct"))) - SL_GAP_CAP_PCT
            if pnl < floor:                                   # tek tikte aşırı boşluk: gerçek stop emri bu kadar kaymaz (LUMIA -14,6 -> ~-6)
                gap_raw, pnl = round(pnl, 3), floor
                px = e * (1.0 + floor / 100.0)
        cost = get_profile(p["group"]).round_trip_cost_pct
        net = pnl - cost
        ref = self.cycle_refs.get(p["cycle_id"], {}).get(p["group"], {})
        rets = []
        for sym, p0 in ref.items():
            t = self._find_tick(ticks, sym)
            if t and _f(t.get("price")) > 0 and p0 > 0:
                rets.append((_f(t.get("price")) / p0 - 1.0) * 100.0)
        uni = statistics.fmean(rets) if len(rets) >= 5 else None
        alpha = round(pnl - uni, 3) if uni is not None else None
        # Hiç hareket etmemiş (kapalı piyasa / donmuş fiyat) seçim 'kayıp' sayılıp öğrenmeyi bozmaz: 18 kapanışın 8'i böyleydi.
        if outcome == "TIMEOUT" and p.get("peak") == e and p.get("trough") == e:
            outcome = "NO_MOVEMENT"
        win = outcome in ("TP", "TRAIL_STOP", "TIMEOUT") and net > 0
        row = dict(p)
        row.update({"closed_ts": now, "exit": px, "outcome": outcome, "pnl_pct": round(pnl, 3),
                    "net_pct": round(net, 3), "universe_ret_pct": None if uni is None else round(uni, 3),
                    "alpha_pct": alpha, "win": bool(win), "learn": outcome not in ("NO_DATA", "NO_MOVEMENT") and not _stale,
                    "mfe_pct": round((p["peak"] / e - 1.0) * 100.0, 3),
                    "mae_pct": round((p["trough"] / e - 1.0) * 100.0, 3)})
        if gap_raw is not None:
            row["gap_raw_pct"] = gap_raw
        row["btc_ret_pct"] = self._btc_ret(p, ticks)
        row["autopsy"] = self._autopsy(row) if (row["learn"] and not win) else []
        if outcome == "SL" or (outcome != "NO_DATA" and not win and net < 0):
            self.state.setdefault("reentry", {})[p["symbol"]] = now + REENTRY_COOLDOWN_S
        if outcome == "SL" and px > 0 and px < e:
            ww = self.state.setdefault("wick_watch", [])
            ww.append({"id": p["id"], "symbol": p["symbol"], "group": p["group"], "entry": e, "exit": px, "closed_ts": now,
                       "peak": px, "trough": px, "last": px, "tp_pct": p.get("tp_pct")})
            self.state["wick_watch"] = ww[-200:]
        return row

    # ------------------------------------------------------------------ stop fitil ölçümü
    def _wick_step(self, ticks: Dict[str, Any], now: float) -> bool:
        """SL çıkışından sonraki 2 sa: fiyat girişe/hedefe döndü mü? Simetrik kontrol: stop mesafesi d kadar YUKARI mı AŞAĞI mı gitti
        (yalnız oynaklıksa ikisi de olur; stop fitile yakalandıysa yukarı >> aşağı). Sonuç state['wick_done'] (accuracy_report.sl_wick)."""
        ww = self.state.get("wick_watch") or []
        if not ww:
            return False
        keep, changed = [], False
        for w in ww:
            t = self._find_tick(ticks, w["symbol"])
            px = _f(t.get("price")) if t else 0.0
            if px > 0:
                w["peak"], w["trough"], w["last"] = max(w["peak"], px), min(w["trough"], px), px
            age = now - w["closed_ts"]
            if age < WICK_WATCH_S:
                keep.append(w)
                continue
            changed = True
            if age > WICK_WATCH_S + 3600 and px <= 0:
                continue                                           # veri gelmedi: ölçüm yok (uydurma yok)
            ex, en = w["exit"], w["entry"]
            d = (en / ex - 1.0) * 100.0                           # stop mesafesi (% , çıkış fiyatına göre)
            up = (w["peak"] / ex - 1.0) * 100.0
            dn = (1.0 - w["trough"] / ex) * 100.0
            tp = w.get("tp_pct")
            self.state.setdefault("wick_done", []).append({
                "id": w["id"], "symbol": w["symbol"], "group": w["group"], "stop_dist_pct": round(d, 3), "up_pct": round(up, 3),
                "down_pct": round(dn, 3), "end_pct": round((w["last"] / ex - 1.0) * 100.0, 3),
                "recovered_entry": bool(w["peak"] >= en), "reached_tp": bool(tp and w["peak"] >= en * (1.0 + float(tp) / 100.0)),
                "up_d": bool(up >= d), "down_d": bool(dn >= d)})
        self.state["wick_watch"] = keep
        self.state["wick_done"] = (self.state.get("wick_done") or [])[-WICK_KEEP:]
        return changed

    def wick_report(self) -> Dict[str, Any]:
        """SL'ler fitile mi yakalanıyor? Grup bazında: girişe dönen %, hedefe ulaşan %, stop mesafesi kadar yukarı/aşağı gidenler.
        n<30 ise kanıt değildir; up_d >> down_d ise stoplar dar (fitil), benzerse yalnız oynaklık."""
        rows = self.state.get("wick_done") or []
        out: Dict[str, Any] = {"watching": len(self.state.get("wick_watch") or []), "n": len(rows), "groups": {}}
        for g in ("CRYPTO", "NASDAQ", "BIST"):
            r = [x for x in rows if x["group"] == g]
            if not r:
                continue
            pct = lambda k: round(100.0 * sum(1 for x in r if x[k]) / len(r), 1)
            out["groups"][g] = {"n": len(r), "recovered_entry_pct": pct("recovered_entry"), "reached_tp_pct": pct("reached_tp"),
                                "up_d_pct": pct("up_d"), "down_d_pct": pct("down_d"),
                                "median_stop_dist_pct": round(statistics.median(x["stop_dist_pct"] for x in r), 2),
                                "median_end_pct": round(statistics.median(x["end_pct"] for x in r), 2),
                                "evidence": "yetersiz (n<30)" if len(r) < 30 else "ölçülebilir"}
        return out

    @staticmethod
    def _btc_ret(p: Dict[str, Any], ticks: Dict[str, Any]) -> Optional[float]:
        b0 = _f(p.get("btc_entry"))
        t = DarwinArenaRotation._find_tick(ticks, "BTCUSDT")
        b1 = _f(t.get("price")) if t else 0.0
        return round((b1 / b0 - 1.0) * 100.0, 3) if b0 > 0 and b1 > 0 else None

    @staticmethod
    def _autopsy(r: Dict[str, Any]) -> List[str]:
        """Kaybeden seçimin nedenleri (birden fazla olabilir). Eşikler fair_rank.ACCEL_LIMITS ve early_signal ile tutarlıdır."""
        tags: List[str] = []
        ctx, feat, g = r.get("ctx") or {}, r.get("feat") or {}, r.get("group", "CRYPTO")
        lim = _fr.ACCEL_LIMITS.get(g, _fr.ACCEL_LIMITS["CRYPTO"])
        c1, c4 = ctx.get("chg_1h"), ctx.get("chg_4h")
        if (c1 is not None and c1 > 0.6 * lim["chg_1h"]) or (c4 is not None and c4 > 0.6 * lim["chg_4h"]):
            tags.append("LATE_ENTRY")                      # limitin %60'ından fazla koşmuştu: erken değil, yarı yolda alındı
        if r.get("btc_ret_pct") is not None and r["btc_ret_pct"] <= -0.6 and g == "CRYPTO":
            tags.append("TAPE_DOWN")                       # tutma süresince BTC düştü: piyasa yönü aleyhteydi
        if feat.get("catalyst") is False:
            tags.append("NO_CATALYST")
        if feat.get("squeeze_pct") is not None and feat["squeeze_pct"] > 0.5:
            tags.append("NO_SQUEEZE")
        tp, sl, mfe = _f(r.get("tp_pct")), _f(r.get("sl_pct")), _f(r.get("mfe_pct"))
        if tp > 0 and mfe >= 0.6 * tp:
            tags.append("GAVE_BACK")                       # hedefe yaklaştı, geri verdi: kısmi kâr/daha sıkı iz sürücü dersi
        elif r.get("outcome") in ("SL", "TRAIL_STOP") and sl > 0 and mfe < 0.25 * sl:
            tags.append("NEVER_WORKED")                    # hiç ivme göstermeden düştü: giriş kanıtı zayıftı
        if r.get("outcome") == "TIMEOUT":
            tags.append("TIMEOUT_FLAT")
        return tags or ["UNEXPLAINED"]

    def _prune_refs(self) -> None:
        live = {p["cycle_id"] for p in self.open_picks}
        for cid in list(self.cycle_refs):
            if cid not in live:
                del self.cycle_refs[cid]
        now = time.time()
        self.state["reentry"] = {s: u for s, u in self.state.get("reentry", {}).items() if u > now}

    # ------------------------------------------------------------------ evrim
    def _maybe_evolve(self) -> Optional[Dict[str, Any]]:
        learn = [p for p in self.closed_picks if p.get("learn", True) and not p.get("fill")]
        # sayaç kapanış ZAMANINA bağlı: liste CLOSED_KEEP'te kırpılınca eski sayı tabanlı sayaç eksiye düşüp evrimi dondurmuştu (22 Eki 2026)
        last = _f(self.state.get("last_evolved_ts"))
        fresh = sum(1 for p in learn if _f(p.get("closed_ts")) > last)
        if fresh < 8 or len(learn) < EVOLVE_MIN_SAMPLES:
            return None
        return self.evolve()

    @staticmethod
    def _edge(rows: List[Dict[str, Any]], getter: Callable[[Dict[str, Any]], Optional[float]], trials: int = 6) -> float:
        """Kanıt kapısından (küme>=30, gün>=3, t>=deneme barajı) geçmeyen özellik için 0.0: gen/ağırlık oynamaz."""
        pairs = [(getter(r), r.get("alpha_pct") if r.get("alpha_pct") is not None else r["net_pct"], *_pick_key(r)) for r in rows]
        ev = _cluster_evidence(pairs, trials)
        return ev["edge"] if ev["ok"] else 0.0

    def evolve(self) -> Dict[str, Any]:
        with self._lock:
            learn = [p for p in self.closed_picks if p.get("learn", True) and not p.get("fill")][-EVOLVE_WINDOW:]
            genes = self.get_genes()
            changes = {}
            genes_before = dict(genes)
            genetic_comps = {"vol": "vol", "xr": "xr", "cmf": "cmf", "fomo": "fomo", "defier": "defier"}
            for comp, _ in genetic_comps.items():
                gname = GENE_OF_COMPONENT[comp]
                # imzalı katkı: gen çarpanı bileşenle aynı yönde ölçeklediği için bileşen değeri yeterli
                edge = self._edge(learn, lambda r, c=comp: r.get("components", {}).get(c), trials=5 + len(self.providers))
                if abs(edge) >= 0.10:
                    genes[gname] = round(_clip(genes[gname] * (1 + GENE_STEP * (1 if edge > 0 else -1)),
                                               GENE_MIN, GENE_MAX), 4)
            for g in genes:
                if genes[g] != genes_before[g]:
                    changes[g] = [genes_before[g], genes[g]]
            # dış sinyal sağlayıcı ağırlıkları
            w = self.state.setdefault("ext_weights", {})
            wchanges = {}
            for name in list(self.providers):
                edge = self._edge(learn, lambda r, n=name: (r.get("signals") or {}).get(n), trials=5 + len(self.providers))
                if abs(edge) >= 0.10:
                    old = _f(w.get(name), 1.0)
                    new = round(_clip(old * (1 + GENE_STEP * (1 if edge > 0 else -1)), 0.0, 2.5), 4)
                    if new != old:
                        w[name] = new
                        wchanges[name] = [old, new]
            win_rate = 100.0 * sum(1 for p in learn if p.get("win")) / max(1, len(learn))
            self._write_genes(genes, win_rate)
            self.state["evolutions"] = int(self.state.get("evolutions", 0)) + 1
            self.state["last_evolved_closed_n"] = len([p for p in self.closed_picks if p.get("learn", True) and not p.get("fill")])
            self.state["last_evolved_ts"] = max([_f(p.get("closed_ts")) for p in learn] + [0.0])
            res = {"gene_changes": changes, "provider_weight_changes": wchanges,
                   "samples": len(learn), "win_rate_pct": round(win_rate, 2)}
            logger.info(f"🧬 [ARENA EVOLUTION] {res}")
            return res

    # ------------------------------------------------------------------ raporlama
    def _late_gate_status(self) -> Dict[str, Any]:
        """Geç-kalma kapısı hükmü bu arenanın kapanan kayıtlarıyla (kilit içinde çağrılır; dosya okumaz)."""
        try:
            from services.engine import late_gate as _lg
            return _lg.evaluate(self.closed_picks)
        except Exception as e:
            return {"error": str(e)}

    def accuracy_report(self) -> Dict[str, Any]:
        with self._lock:
            rows = [p for p in self.closed_picks if p.get("learn", True)]

            def agg(sel):
                if not sel:
                    return {"n": 0}
                al = [r["alpha_pct"] for r in sel if r.get("alpha_pct") is not None]
                return {"n": len(sel),
                        "hit_rate_pct": round(100.0 * sum(1 for r in sel if r["win"]) / len(sel), 2),
                        "avg_net_pct": round(statistics.fmean(r["net_pct"] for r in sel), 3),
                        "avg_alpha_pct": round(statistics.fmean(al), 3) if al else None}
            return {
                "overall": agg(rows),
                "by_group": {g: agg([r for r in rows if r["group"] == g]) for g in QUOTA},
                "by_rank": {str(k): agg([r for r in rows if r["rank"] == k]) for k in range(1, 5)},
                "by_kind": {k: agg([r for r in rows if r["kind"] == k]) for k in ("ROTATION", "EXTRA")},
                "muazzam_only": agg([r for r in rows if r.get("muazzam")]),
                "probe_vs_main": {"probe": agg([r for r in rows if r.get("probe")]), "main": agg([r for r in rows if not r.get("probe")])},
                "fill_vs_elite": {"fill": agg([r for r in rows if r.get("fill") and not r.get("late") and not r.get("flash_slot")]),
                                  "fill_late": agg([r for r in rows if r.get("fill") and r.get("late") and not r.get("flash_slot")]),
                                  "elite": agg([r for r in rows if not r.get("fill")])},
                "late_gate": self._late_gate_status(),
                "fill_thin_surge": {"thin": agg([r for r in rows if r.get("thin")]),
                                    "surge_slot": agg([r for r in rows if r.get("surge_slot")]),
                                    "other_fill": agg([r for r in rows if r.get("fill") and not r.get("thin") and not r.get("surge_slot") and not r.get("flash_slot")])},
                # FLASH YARIŞI karnesi: flash adayları (ana seçimde ya da garantili yuvada) diğerlerine karşı; hüküm kuralı: n>=30, >=3 gün, deneme barajı
                "flash_report": {"flash": agg([r for r in rows if r.get("flash")]), "rest": agg([r for r in rows if not r.get("flash")]),
                                 "lane_slot": agg([r for r in rows if r.get("flash_slot")]),
                                 "in_main_selection": agg([r for r in rows if r.get("flash") and not r.get("flash_slot")]),
                                 "days": len({int(float(r.get("closed_ts", 0)) // 86400) for r in rows if r.get("flash")})},
                "by_entry_chg_4h": {lab: agg([r for r in rows if self._bucket4h(r) == lab]) for lab in ("<0", "0-1", "1-3", ">3", "?")},
                "accel_blocked": self.state.get("accel_blocked", {}),
                "early_detection": self.early_detection_report(),
                "loss_causes": self._loss_causes(rows),
                "exit_rules": self._exit_rules(rows),
                "sl_wick": self.wick_report(),
                "policy_tournament": self.policy_tournament(),
                "ranker_race": self.ranker_report(),
                "open_now": len(self.open_picks),
                "evolutions": self.state.get("evolutions", 0),
                "genes": self.get_genes(),
                "provider_weights": self.state.get("ext_weights", {}),
                "last_cycle_ts": self.state.get("last_cycle_ts"),
            }

    @staticmethod
    def _exit_rules(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Dinamik çıkış kuralı bazında karne: kuralın tetiklendiği seçimlerin ortalama net getirisi/isabeti ve hiç tetiklenmeyenlerle kıyas."""
        def agg(sel):
            return {"n": len(sel), "avg_net_pct": round(statistics.fmean(r["net_pct"] for r in sel), 3) if sel else None,
                    "hit_rate_pct": round(100.0 * sum(1 for r in sel if r["win"]) / len(sel), 1) if sel else None}
        names = sorted({n for r in rows for n in (r.get("dx_rules") or [])})
        return {"none_fired": agg([r for r in rows if not r.get("dx_rules")]),
                "by_rule": {n: agg([r for r in rows if n in (r.get("dx_rules") or [])]) for n in names}}

    @staticmethod
    def _loss_causes(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
        losers = [r for r in rows if not r.get("win")]
        cnt: Dict[str, int] = {}
        for r in losers:
            for tg in r.get("autopsy") or []:
                cnt[tg] = cnt.get(tg, 0) + 1
        return {"losers": len(losers), "tags": dict(sorted(cnt.items(), key=lambda kv: -kv[1]))}

    @staticmethod
    def _bucket4h(r: Dict[str, Any]) -> str:
        v = (r.get("ctx") or {}).get("chg_4h")
        if v is None:
            return "?"
        return "<0" if v < 0 else "0-1" if v < 1 else "1-3" if v < 3 else ">3"

    # ------------------------------------------------------------------ Ar-Ge günlüğü
    def _write_journal(self, cycle: Dict[str, Any]) -> None:
        """Her ROTATION dalgasından sonra bulgu/teşhis/yapılandırma kaydı (services/engine/darwin_journal.py). Hata döngüyü bozmaz."""
        try:
            from services.engine import darwin_journal as DJ
            path = os.path.join(self.data_dir, "darwin_journal.json")
            prev = (DJ.read_journal(path, 1) or [None])[-1]
            gov = (_read_json(os.path.join(self.data_dir, "learning_governor.json"), {}) or {}).get("history", [])
            sniff = str((_read_json(os.path.join(self.data_dir, "darwin_evolution_state.json"), {}) or {}).get("market_sniff_summary", ""))
            report = self.accuracy_report()
            with self._lock:
                closed = list(self.closed_picks)
            extra, src_sum = [], None
            try:
                from services.engine.source_scorecard import source_scorecard
                extra = source_scorecard.changes_since(float((prev or {}).get("ts", time.time() - 7200)))
                src_sum = {k: v for k, v in source_scorecard.summary(3).items() if k != "all"}
            except Exception:
                pass
            entry = DJ.build_entry(time.time(), cycle, report, closed, prev, gov, self._regime(), sniff, extra, src_sum)
            # DAVRANIŞ ATLASI (Darwin SS birimi): rejim, tür x rejim davranışı ve şu an 'çöken' (bu rejimde bunu yapmayan) varlıklar
            try:
                from services.engine.behavior_atlas import behavior_atlas
                _as = behavior_atlas.summary()
                entry["behavior_atlas"] = _as
                if _as.get("collapsed_now"):
                    entry["findings"].append({
                        "id": "olasilik_alani", "level": "ölçüldü" if _as.get("veto_enforced") else "ipucu", "n": len(_as["collapsed_now"]),
                        "t": None,
                        "text": (f"Olasılık alanı ({_as.get('regime_now')}): {len(_as['collapsed_now'])} varlıkta P(TP önce) başabaşın altında "
                                 f"(>= %90 güven): " + ", ".join(f"{v['symbol']} %{v['p_tp_first'] * 100:.0f}" for v in _as["collapsed_now"][:6])
                                 + (" — podyumdan elendi." if _as.get("veto_enforced") else " — GÖZLEM (zorlama kapalı).")),
                    })
            except Exception:
                pass
            DJ.append_entry(path, entry)
            logger.info(f"📓 [DARWIN AR-GE GÜNLÜĞÜ] {entry['time_trt']} TSİ: pencere n={entry['window'].get('n', 0)}, "
                        f"{len(entry['findings'])} bulgu, {len(entry['applied_changes'])} yapılandırma değişikliği, {len(entry['hypotheses'])} hipotez")
        except Exception as e:
            logger.warning(f"[DARWIN AR-GE GÜNLÜĞÜ] yazılamadı: {type(e).__name__}: {e}")

    # ------------------------------------------------------------------ zamanlama
    @staticmethod
    def slot_for(now_ts: float) -> Dict[str, Any]:
        """TSİ duvar saatine göre 30 dk'lık slot + dalga türü."""
        dt = datetime.fromtimestamp(now_ts, TRT)
        minute_slot = 0 if dt.minute < 30 else 30
        slot = dt.strftime("%Y%m%d-%H") + f"{minute_slot:02d}"
        kind = "ROTATION" if (dt.hour % 2 == 0 and minute_slot == 0) else "EXTRA"
        nxt = dt.replace(minute=minute_slot, second=0, microsecond=0) + timedelta(minutes=30)
        return {"slot": slot, "kind": kind, "next_ts": nxt.timestamp()}

    def due(self, now_ts: Optional[float] = None) -> Optional[str]:
        """Bu 30 dk'lık slot için dalga henüz atılmadıysa türünü döner."""
        s = self.slot_for(now_ts or time.time())
        if self.state.get("last_slot") == s["slot"]:
            return None
        return s["kind"]

    async def run_loop(self, tick_source: Callable[[], Dict[str, Any]], poll_seconds: int = 30) -> None:
        import asyncio
        logger.info("🏛️ [ARENA ROTATION] 2s rotasyon + 30dk ekstra dalga döngüsü başladı.")
        boot_ts = time.time()
        warm = False                     # ısınma kapısı geçildi mi
        staged = True                    # açılış sonrası ilk dalga yalnız elit çekirdek
        while True:
            try:
                ticks = tick_source() or {}
                if ticks:
                    if not warm:
                        try:
                            from services.engine import rank_bridge
                            fresh = rank_bridge.is_fresh()
                        except Exception:
                            fresh = False
                        warm, note = boot_gate(time.time() - boot_ts, fresh)
                        self.boot_note = note
                        if warm:
                            logger.info(f"🏛️ [ARENA ROTATION] ısınma tamam ({note}); ilk dalga aşamalı (yalnız elit çekirdek).")
                    kind = self.due() if warm else None
                    if kind:
                        s = self.slot_for(time.time())
                        res = self.run_cycle(ticks, kind, staged=staged)
                        # Slot, ancak seçim yapabildiysek mühürlenir; veri yoksa bir sonraki turda yeniden denenir.
                        if res["picks"]:
                            self.state["last_slot"] = s["slot"]
                            self._save()
                            staged = False
                            if kind == "ROTATION":
                                self._write_journal(res)       # 2 saatlik Ar-Ge günlüğü (bulgu / teşhis / yapılandırma)
                    else:
                        self.track(ticks)    # ısınmada da açık seçimlerin TP/SL/iz sürücüsü işler
            except Exception as e:
                self.state["last_error"] = f"{type(e).__name__}: {e}"
                logger.error(f"[ARENA ROTATION] döngü hatası: {e}")
            await asyncio.sleep(poll_seconds)


darwin_arena_rotation = DarwinArenaRotation()
