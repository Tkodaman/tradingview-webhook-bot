"""
DARWİN KONTROL KOLU — "öğrenme gerçekten katkı veriyor mu?" (19 Eki 2026; GÖLGE, hiçbir işlemi/pozisyonu değiştirmez)
======================================================================================================================
Soru: arena genleri (25 evrim), sağlayıcı ağırlıkları ve router Darwin bonusu/cezası ile seçim yapıyor; bu öğrenilmiş girdiler dondurulmuş bir
(hiç öğrenmemiş) arenaya göre daha iyi adaylar seçiyor mu? Düşüş/yükseliş günü etkisi iki kolda da aynı olduğu için yalnız eşleşmiş kıyas anlamlıdır.
Yöntem (yan etkisiz, aynı adaylar):
  * Her arena dalgasında elit adayların SAKLI bileşenlerinden (vol/xr/cmf/fomo/defier, momentum, sağlayıcı sinyalleri, güven) iki puan hesaplanır:
      AKTİF  : gerçekte kullanılan puan (öğrenilmiş genler + ağırlıklar + Darwin bonusu)
      KONTROL: genler=1.0, sağlayıcı ağırlıkları=1.0, router Darwin bonusu çıkarılmış (conf - darwin_boost)
    Aynı kota ve aynı sıralama kuralıyla KONTROL'ün elit seçimi çıkarılır; ikisi deftere yazılır (data_dir/darwin_control_cycles.jsonl).
  * Etiketleme (kripto; Binance 5 dk mum): rank_variant_tournament ile AYNI kural (+%4 / -%2 / 180 dk, aynı maliyet). Önbellekli, bütçeli.
  * Karar: yalnız İKİ kolun FARKLI seçtiği dalgalar; dalga içinde yalnız-AKTİF seçimlerin ort. neti - yalnız-KONTROL seçimlerinin ort. neti.
    Hüküm: n>=30 farklı dalga, >=3 gün, |t| >= deneme barajı (2 kanal) ve gün işaretlerinin >=2/3'ü aynı yönde. Aksi halde 'kanıt birikiyor'.
Bu modül hiçbir şeyi otomatik değiştirmez: 'öğrenme zarar veriyor' hükmü çıksa bile dondurma kararı kullanıcınındır.
"""
from __future__ import annotations

import json
import math
import os
import statistics
import threading
import time
from typing import Any, Callable, Dict, List, Optional

CYCLES_FILE = "darwin_control_cycles.jsonl"
LABELS_FILE = "darwin_control_labels.json"
HOLD_MIN, TARGET, SL, COST = 180.0, 4.0, 2.0, 0.2          # rank_variant_tournament ile aynı etiket kuralı
SETTLE_S = HOLD_MIN * 60 + 600.0
MAX_FETCH_PER_RUN = 120
MIN_DIFF_CYCLES, MIN_DAYS = 30, 3
KEEP_S = 14 * 86400.0
MAX_LINES = 4000
_lock = threading.Lock()


def _f(v: Any, d: float = 0.0) -> float:
    try:
        x = float(v)
        return x if x == x else d
    except (TypeError, ValueError):
        return d


def _clip(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def control_score(r: Dict[str, Any], boost: float) -> float:
    """SAF: arena puanı = güven + momentum + Σ bileşen·gen + ext. KONTROL: gen=1, sağlayıcı ağırlığı=1, güvenden router Darwin bonusu çıkarılır."""
    comps = r.get("components") or {}
    sig = r.get("signals") or {}
    conf = _f((r.get("tick") or {}).get("confidence"), 50.0) - boost
    ext = _clip(sum(_f(v) for v in sig.values()) * 6.0, -12.0, 12.0)
    return conf + _f(r.get("momentum")) + sum(_f(v) for v in comps.values()) + ext


def control_ranked(ranked: Dict[str, List[Dict[str, Any]]], boost_of: Callable[[str], float]) -> Dict[str, List[Dict[str, Any]]]:
    """SAF: aynı adaylar, KONTROL puanıyla, arenanın sıralama kuralıyla ((rütbe, probe_key | puan) azalan)."""
    out: Dict[str, List[Dict[str, Any]]] = {}
    for g, lst in ranked.items():
        new = [dict(r, score=round(control_score(r, boost_of(str(r.get("symbol")))), 3)) for r in lst]
        new.sort(key=lambda r: (r.get("tier", 2), r["probe_key"] if r.get("probe") else r["score"]), reverse=True)
        out[g] = new
    return out


def random_ranked(ranked: Dict[str, List[Dict[str, Any]]], cycle_id: str) -> Dict[str, List[Dict[str, Any]]]:
    """SAF: TABAKALI RASTGELE kol (23 Eki 2026). Öğrenilmiş puanı çıkarmak yetmedi: 152 dalganın 150'sinde kontrol = aktif (kota >= aday ya da tier
    sıralaması baskın). Burada aynı adaylar, rütbe (tier) katmanı korunarak ama katman İÇİ sıra tohumlu rastgele; asıl soru 'öğrenme/puan
    rastgeleden iyi mi'. Tohum dalga kimliği: tekrarlanabilir."""
    import zlib
    import random
    rng = random.Random(zlib.crc32(str(cycle_id).encode()))
    out: Dict[str, List[Dict[str, Any]]] = {}
    for g, lst in ranked.items():
        new = list(lst)
        rng.shuffle(new)
        new.sort(key=lambda r: r.get("tier", 2), reverse=True)        # kararlı sıralama: katman korunur, katman içi karışık
        out[g] = new
    return out


def _arm(lst: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{"s": r.get("symbol"), "g": r.get("group"), "px": _f((r.get("tick") or {}).get("price")), "t": r.get("tier"), "sc": r.get("score")} for r in lst]


def record_cycle(arena: Any, ranked: Dict[str, List[Dict[str, Any]]], actual: List[Dict[str, Any]], quota: Dict[str, int],
                 cycle_id: str, kind: str, now: float) -> Optional[Dict[str, Any]]:
    """Dalga başına bir kayıt. Hata ticaret/arena hattını etkilemez (çağıran try/except içinde)."""
    from services.engine.darwin_arena_rotation import bridge_row
    miss = [0]

    def boost_of(sym: str) -> float:
        row = bridge_row(sym)
        if not row or row.get("darwin_boost") is None:
            miss[0] += 1
            return 0.0
        return _f(row.get("darwin_boost"))

    ctl = arena._select(control_ranked(ranked, boost_of), quota)
    rnd = arena._select(random_ranked(ranked, cycle_id), quota)
    if not actual and not ctl:
        return None
    rec = {"ts": round(now, 1), "id": cycle_id, "kind": kind, "actual": _arm(actual), "control": _arm(ctl), "random": _arm(rnd),
           "boost_missing": miss[0]}
    path = os.path.join(arena.data_dir, CYCLES_FILE)
    with _lock:
        os.makedirs(arena.data_dir, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def _read_cycles(data_dir: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    try:
        with open(os.path.join(data_dir, CYCLES_FILE), encoding="utf-8") as fh:
            for line in fh:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return out


def _read_labels(data_dir: str) -> Dict[str, List[Any]]:
    try:
        with open(os.path.join(data_dir, LABELS_FILE), encoding="utf-8") as fh:
            d = json.load(fh)
            return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_atomic(path: str, data: Any) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
    os.replace(tmp, path)


def label_pending(data_dir: str, now: Optional[float] = None, fetch: Optional[Callable] = None, budget: int = MAX_FETCH_PER_RUN) -> Dict[str, Any]:
    """Sonucu kesinleşmiş (3 sa 10 dk geçmiş) kripto seçimlerini Binance mumlarıyla etiketle; önbellekli; eski kayıtları buda."""
    from services.engine import outcome_label as OL
    now = time.time() if now is None else now
    if fetch is None:
        from services.engine.board_learner import _binance_candles as fetch
    with _lock:
        cycles = _read_cycles(data_dir)
        labels = _read_labels(data_dir)
        done = fetched = 0
        for c in cycles:
            if c["ts"] + SETTLE_S > now:
                continue
            for arm in ("actual", "control", "random"):
                for p in c.get(arm, []):
                    if p.get("g") != "CRYPTO" or p.get("px", 0) <= 0:
                        continue
                    key = f"{p['s']}|{c['ts']}"
                    if key in labels:
                        continue
                    if fetched >= budget:
                        break
                    fetched += 1
                    try:
                        cs = fetch(p["s"], float(c["ts"]), int(HOLD_MIN / 5) + 1)
                        lab = OL.label_path(float(p["px"]), cs, TARGET, SL, COST, HOLD_MIN)
                    except Exception:
                        continue
                    labels[key] = [lab["outcome"], float(lab["net_pct"])] if lab else ["?", 0.0]
                    done += 1
        cut = now - KEEP_S
        cycles = [c for c in cycles if c["ts"] >= cut][-MAX_LINES:]
        labels = {k: v for k, v in labels.items() if float(k.rsplit("|", 1)[1]) >= cut}
        try:
            tmp = os.path.join(data_dir, CYCLES_FILE) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                for c in cycles:
                    fh.write(json.dumps(c, ensure_ascii=False) + "\n")
            os.replace(tmp, os.path.join(data_dir, CYCLES_FILE))
            _write_atomic(os.path.join(data_dir, LABELS_FILE), labels)
        except OSError:
            pass
    return {"labeled": done, "fetches": fetched}


def _t_stat(xs: List[float]) -> Optional[float]:
    if len(xs) < 3:
        return None
    sd = statistics.stdev(xs)
    return statistics.fmean(xs) / (sd / math.sqrt(len(xs))) if sd > 0 else None


def evaluate(cycles: List[Dict[str, Any]], labels: Dict[str, List[Any]], ref: str = "control") -> Dict[str, Any]:
    """SAF: eşleşmiş kıyas. Yalnız her iki kolun da KRİPTO seçimleri etiketlenmiş ve seçimleri FARKLI olan dalgalar karara girer."""
    from services.engine.trial_bar import required_t
    need = required_t(2)
    n_cycles = overlap_sum = overlap_den = 0
    diffs: List[float] = []
    by_day: Dict[int, List[float]] = {}
    arm_a: List[float] = []
    arm_c: List[float] = []
    boost_missing = 0
    for c in cycles:
        def nets(arm):
            out = {}
            for p in c.get(arm, []):
                if p.get("g") != "CRYPTO":
                    continue
                lab = labels.get(f"{p['s']}|{c['ts']}")
                if lab and lab[0] != "?":
                    out[p["s"]] = float(lab[1])
            return out
        a, k = nets("actual"), nets(ref)
        sa = {p["s"] for p in c.get("actual", []) if p.get("g") == "CRYPTO"}
        sk = {p["s"] for p in c.get(ref, []) if p.get("g") == "CRYPTO"}
        if not sa and not sk:
            continue
        if len(a) != len(sa) or len(k) != len(sk):
            continue                       # etiketi eksik dalga karara girmez (yarım sonuç yok)
        n_cycles += 1
        boost_missing += int(c.get("boost_missing", 0))
        overlap_sum += len(sa & sk)
        overlap_den += max(len(sa), 1)
        arm_a += list(a.values())
        arm_c += list(k.values())
        only_a = [a[s] for s in sa - sk]
        only_k = [k[s] for s in sk - sa]
        if only_a and only_k:
            d = statistics.fmean(only_a) - statistics.fmean(only_k)
            diffs.append(d)
            by_day.setdefault(int(c["ts"] // 86400), []).append(d)
    days = len(by_day)
    t = _t_stat(diffs)
    day_means = [statistics.fmean(v) for v in by_day.values()]
    out = {"labeled_cycles": n_cycles, "diff_cycles": len(diffs), "days": days,
           "overlap_pct": round(100.0 * overlap_sum / overlap_den, 1) if overlap_den else None,
           "aktif_net": round(statistics.fmean(arm_a), 3) if arm_a else None, "kontrol_net": round(statistics.fmean(arm_c), 3) if arm_c else None,
           "fark_net": round(statistics.fmean(diffs), 3) if diffs else None, "t": None if t is None else round(t, 2), "need_t": need,
           "gun_fark": {str(d): round(statistics.fmean(v), 3) for d, v in sorted(by_day.items())},
           "boost_missing": boost_missing}
    pos = sum(1 for m in day_means if m > 0)
    neg = sum(1 for m in day_means if m < 0)
    if len(diffs) < MIN_DIFF_CYCLES or days < MIN_DAYS or t is None:
        out["verdict"], out["why"] = "KANIT_BİRİKİYOR", f"farklı seçilen dalga {len(diffs)}/{MIN_DIFF_CYCLES}, gün {days}/{MIN_DAYS}"
    elif t >= need and pos >= math.ceil(days * 2 / 3):
        out["verdict"], out["why"] = "ÖĞRENME_KATKI_VERİYOR", f"öğrenilmiş seçim kontrolden iyi (t={t:.2f}, günlerin {pos}/{days}'i pozitif)"
    elif t <= -need and neg >= math.ceil(days * 2 / 3):
        out["verdict"], out["why"] = "ÖĞRENME_ZARAR_VERİYOR", f"öğrenilmiş seçim kontrolden kötü (t={t:.2f}, günlerin {neg}/{days}'i negatif): dondurma kararı kullanıcınındır"
    else:
        out["verdict"], out["why"] = "FARK_YOK", f"fark anlamsız (t={t:.2f}): öğrenmenin katkısı kanıtlanamadı"
    return out


def report(data_dir: str) -> Dict[str, Any]:
    with _lock:
        cycles, labels = _read_cycles(data_dir), _read_labels(data_dir)
    rep = evaluate(cycles, labels)
    rnd = evaluate([c for c in cycles if "random" in c], labels, "random")
    rep["rastgele_kol"] = {k: rnd.get(k) for k in ("labeled_cycles", "diff_cycles", "days", "overlap_pct", "aktif_net", "kontrol_net", "fark_net", "t", "need_t", "verdict", "why")}
    rep["recorded_cycles"] = len(cycles)
    rep["mode"] = "GÖLGE (hiçbir işlemi değiştirmez; dondurma kararı kullanıcınındır)"
    return rep


def scheduled_label() -> None:
    """Zamanlayıcı (2 saatte bir): hata yutulur, ticaret hattını etkilemez."""
    try:
        from core.logger import logger
        from services.engine.darwin_arena_rotation import darwin_arena_rotation as arena
        res = label_pending(arena.data_dir)
        rep = report(arena.data_dir)
        logger.info(f"🧪 [DARWİN KONTROL] etiket {res['labeled']} (mum {res['fetches']}) | dalga {rep['labeled_cycles']} farklı {rep['diff_cycles']} gün {rep['days']} "
                    f"| fark {rep['fark_net']} t={rep['t']} | {rep['verdict']}")
    except Exception as e:
        try:
            from core.logger import logger
            logger.warning(f"[DARWİN KONTROL] tur hatası: {e}")
        except Exception:
            pass
