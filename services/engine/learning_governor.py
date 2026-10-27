"""
ÖĞRENME YÖNETİCİSİ — kendi kendini denetleyen, yarıştıran ve ayarlayan döngü (HİÇBİR ŞEY ELLE TETİKLENMEZ)
================================================================================================================
Başlangıçta main.py bir kez görev açar; sonrasında 10 dakikada bir şunları KENDİLİĞİNDEN yapar:
  1. ÇIKIŞ POLİTİKASI YARIŞI sonucu: eşleştirilmiş fark yeterince büyük VE anlamlıysa canlı çıkış politikası değişir (FIXED/TRAIL/DYN/DYN_PLUS).
  2. SIRALAYICI YARIŞI sonucu: rölatif güç sıralayıcısı router'dan anlamlı biçimde iyi/kötüyse `rs_weight` küçük adımla ayarlanır.
  3. İVME EŞİĞİ: limitin yarısını aşan girişler ile aşmayanların net getirisi kıyaslanır; anlamlı fark varsa `accel_scale` küçük adımla ayarlanır.
  3b. DEVAM EŞİKLERİ: DEVAM (yükselmiş ama bitmemiş) girişlerin net getirisi diğer ana girişlerle kıyaslanır; `cont_slack` küçük adımla ayarlanır.
  4. TIER-1 PROBE ve ÖLÇEKLİ GİRİŞ kararı (bilgi; canlı tier-1 giriş yolu bağlı olmadığından yalnız karneye yazılır).
  5. KENDİ KENDİNİ DENETLEME: veri hattı, köprü tazeliği, arena döngüsü, denetim/yarış akışı, yönetici canlılığı kontrol edilir; bozulma loglanır.
GÜVENLİK İLKELERİ
  * Değişiklik yalnız yeterli örnek (n) + anlamlılık (t) + asgari etki büyüklüğü varsa yapılır; aksi halde "yetersiz kanıt" ve mevcut değer korunur.
  * Adım küçüktür, sınırlıdır (learned_params.BOUNDS) ve politika değişimi arasında asgari bekleme vardır (histerezis).
  * Her karar kanıtıyla birlikte `history`ye yazılır (denetlenebilir); dosya yoksa/bozuksa sistem varsayılanlarla çalışır.
  * Yönetici kapalı/çökmüş olsa bile ticaret hattı etkilenmez.
"""
from __future__ import annotations

import asyncio
import json
import os
import statistics
import tempfile
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.logger import logger
from services.engine import board_learner as _bl
from services.engine import fair_rank as _fr
from services.engine import learned_params as LP
from services.risk_engine import exit_policies as XP

INTERVAL_S = 600.0
POLICY_MIN_N = 40
POLICY_MIN_T = 2.0
POLICY_MIN_GAIN = 0.05            # yüzde puan (eşleştirilmiş ortalama fark)
POLICY_MIN_GAP_S = 24 * 3600.0    # iki politika değişimi arası asgari bekleme
DEFAULT_POLICY = "DYN_PLUS"
# 27 Eki admin kararı: canlı çıkış politikası SABİT (BE + kademe/TP1 + iz sürücü + dinamik TP/SL tüm alınan varlıklarda aktif kalsın).
# Neden: yönetici 26 Eki 15:13'te DYN_PLUS -> FIXED'e çevirdi (son 300 yarışta +0,05 puan, ince fark); FIXED'de dinamik adım YOK, gerçek TR
# pozisyonları yalnız sabit SL/TP ile kaldı. Tüm geçmişte (747 yarış) DYN_PLUS FIXED'den hafif iyiydi. None -> yönetici yine seçer.
PINNED_LIVE_POLICY: Optional[str] = "DYN_PLUS"
RS_MIN_N, RS_T, RS_STEP, RS_MIN_NEW = 30, 2.0, 0.10, 10
ACCEL_MIN_N, ACCEL_STEP, ACCEL_MIN_DIFF = 20, 0.05, 0.20
CONT_MIN_N, CONT_STEP, CONT_MIN_DIFF = 20, 0.05, 0.20
HISTORY_KEEP = 200


# ── saf karar fonksiyonları (test edilebilir) ───────────────────────────────────────────────────────
def pinned_policy_action(current: str, pinned: Optional[str]) -> Optional[str]:
    """SAF: sabitleme varsa ve mevcut politika farklıysa uygulanacak politika; yoksa None (yönetici serbest ya da zaten sabit)."""
    return pinned if (pinned and pinned in XP.RACE_POLICIES and current != pinned) else None


def choose_policy(current: str, rows: List[Dict[str, Any]], now: float, last_change: float) -> Tuple[Optional[str], Dict[str, Any]]:
    """Eşleştirilmiş farkla en iyi politika. (yeni_politika | None, kanıt). Bekleme süresi dolmadıysa ya da kanıt yetersizse None."""
    ev: Dict[str, Any] = {"current": current, "n": len(rows)}
    if len(rows) < POLICY_MIN_N:
        ev["why"] = f"yetersiz kanıt (n={len(rows)} < {POLICY_MIN_N})"
        return None, ev
    if now - last_change < POLICY_MIN_GAP_S:
        ev["why"] = "histerezis: son değişimden bu yana bekleme süresi dolmadı"
        return None, ev
    best, best_mean = None, 0.0
    cands = {}
    for cand in XP.RACE_POLICIES:
        if cand == current:
            continue
        st = XP.paired_stats(rows, cand, current)
        cands[cand] = st
        if st["n"] >= POLICY_MIN_N and st["t"] is not None and st["t"] >= POLICY_MIN_T and st["mean"] >= POLICY_MIN_GAIN and st["mean"] > best_mean:
            best, best_mean = cand, st["mean"]
    ev["candidates"] = cands
    if best:
        ev["why"] = f"{best} eşleştirilmiş fark +{best_mean} (t>={POLICY_MIN_T})"
    else:
        ev["why"] = "hiçbir politika anlamlı biçimde daha iyi değil"
    return best, ev


def _welch(a: List[float], b: List[float]) -> Tuple[float, Optional[float]]:
    ma, mb = statistics.fmean(a), statistics.fmean(b)
    va, vb = statistics.variance(a), statistics.variance(b)
    se = (va / len(a) + vb / len(b)) ** 0.5
    return ma - mb, (None if se <= 0 else (ma - mb) / se)


def tune_accel_scale(current: float, closed: List[Dict[str, Any]]) -> Tuple[Optional[float], Dict[str, Any]]:
    """Limitin yarısını aşan (yüksek oran) girişler düşük oranlılardan anlamlı kötüyse limit sıkılaşır; anlamlı iyiyse gevşer (küçük adım)."""
    lo_l, hi_l = [], []
    for r in closed[-300:]:
        if not r.get("learn", True) or r.get("net_pct") is None:
            continue
        ctx = r.get("ctx") or {}
        base = _fr.ACCEL_LIMITS.get(r.get("group", "CRYPTO"), _fr.ACCEL_LIMITS["CRYPTO"])
        ratios = [ctx[k] / base[k] for k in ("chg_1h", "chg_4h") if ctx.get(k) is not None and base[k] > 0]
        if not ratios:
            continue
        (hi_l if max(ratios) >= 0.5 else lo_l).append(float(r["net_pct"]))
    ev: Dict[str, Any] = {"n_low": len(lo_l), "n_high": len(hi_l), "scale": current}
    if len(lo_l) < ACCEL_MIN_N or len(hi_l) < ACCEL_MIN_N:
        ev["why"] = "yetersiz kanıt"
        return None, ev
    diff, t = _welch(hi_l, lo_l)
    ev.update({"diff": round(diff, 4), "t": None if t is None else round(t, 3)})
    lo_b, hi_b = LP.BOUNDS["accel_scale"]
    if t is not None and diff <= -ACCEL_MIN_DIFF and t <= -1.5 and current > lo_b:
        ev["why"] = "ivmeye yakın girişler anlamlı kötü -> limit sıkılaşır"
        return round(max(lo_b, current * (1 - ACCEL_STEP)), 4), ev
    if t is not None and diff >= ACCEL_MIN_DIFF and t >= 2.0 and current < hi_b:
        ev["why"] = "ivmeye yakın girişler anlamlı iyi -> limit gevşer"
        return round(min(hi_b, current * (1 + ACCEL_STEP)), 4), ev
    ev["why"] = "anlamlı fark yok"
    return None, ev


def tune_cont_slack(current: float, closed: List[Dict[str, Any]]) -> Tuple[Optional[float], Dict[str, Any]]:
    """DEVAM adaylarının (yükselmiş ama bitmemiş) net getirisi, aynı arenadaki diğer ana (probe olmayan) girişlerden anlamlı kötüyse
    eşikler sıkılaşır (cont_slack azalır); anlamlı iyiyse gevşer. Yetersiz kanıt = değişiklik yok (varsayılan 0.5)."""
    cont, rest = [], []
    for r in closed[-400:]:
        if not r.get("learn", True) or r.get("net_pct") is None or r.get("probe"):
            continue
        ph = (r.get("feat") or {}).get("phase")
        if ph is None:
            continue
        (cont if ph == "CONTINUATION" else rest).append(float(r["net_pct"]))
    ev: Dict[str, Any] = {"n_cont": len(cont), "n_rest": len(rest), "slack": current}
    if len(cont) < CONT_MIN_N or len(rest) < CONT_MIN_N:
        ev["why"] = "yetersiz kanıt"
        return None, ev
    diff, t = _welch(cont, rest)
    ev.update({"diff": round(diff, 4), "t": None if t is None else round(t, 3)})
    lo_b, hi_b = LP.BOUNDS["cont_slack"]
    if t is not None and diff <= -CONT_MIN_DIFF and t <= -1.5 and current > lo_b:
        ev["why"] = "DEVAM adayları anlamlı kötü -> eşikler sıkılaşır"
        return round(max(lo_b, current - CONT_STEP), 4), ev
    if t is not None and diff >= CONT_MIN_DIFF and t >= 2.0 and current < hi_b:
        ev["why"] = "DEVAM adayları anlamlı iyi -> eşikler gevşer"
        return round(min(hi_b, current + CONT_STEP), 4), ev
    ev["why"] = "anlamlı fark yok"
    return None, ev


def tune_rs_weight(current: float, ranker: Dict[str, Any], last_n: int) -> Tuple[Optional[float], Dict[str, Any], int]:
    """RS sıralayıcısının ROUTER'a göre eşleştirilmiş farkı anlamlıysa rs_weight ±%10 (yeni örnek >= 10 olmadan tekrar değişmez)."""
    rs = ranker.get("RS") or {}
    n = int(rs.get("n", 0))
    ev = {"n": n, "mean": rs.get("vs_ROUTER_mean"), "t": rs.get("vs_ROUTER_t"), "weight": current}
    if n < RS_MIN_N or rs.get("vs_ROUTER_t") is None:
        ev["why"] = "yetersiz kanıt"
        return None, ev, last_n
    if n - last_n < RS_MIN_NEW:
        ev["why"] = "son ayarlamadan bu yana yeterli yeni denetim yok"
        return None, ev, last_n
    lo, hi = LP.BOUNDS["rs_weight"]
    if rs["vs_ROUTER_t"] >= RS_T and rs["vs_ROUTER_mean"] > 0 and current < hi:
        ev["why"] = "RS sıralayıcısı router'dan anlamlı iyi -> ağırlık artar"
        return round(min(hi, current * (1 + RS_STEP)), 4), ev, n
    if rs["vs_ROUTER_t"] <= -RS_T and rs["vs_ROUTER_mean"] < 0 and current > lo:
        ev["why"] = "RS sıralayıcısı router'dan anlamlı kötü -> ağırlık azalır"
        return round(max(lo, current * (1 - RS_STEP)), 4), ev, n
    ev["why"] = "anlamlı fark yok"
    return None, ev, last_n


def learn_exit_scales_wrapper(labels: List[Dict[str, Any]], cur_tp: float, cur_sl: float) -> Tuple[Optional[Tuple[float, float]], Dict[str, Any]]:
    return _bl.learn_exit_scales(labels, cur_tp, cur_sl, LP.BOUNDS["exit_tp_scale"], LP.BOUNDS["exit_sl_scale"])


def probe_verdict(acc: Dict[str, Any], tournament: Dict[str, Any]) -> Dict[str, Any]:
    pm = acc.get("probe_vs_main") or {}
    p, m = pm.get("probe") or {}, pm.get("main") or {}
    out: Dict[str, Any] = {"probe_n": p.get("n", 0), "main_n": m.get("n", 0)}
    if p.get("n", 0) >= 30 and m.get("n", 0) >= 30 and p.get("avg_net_pct") is not None and m.get("avg_net_pct") is not None:
        out["probe_ok"] = bool(p["avg_net_pct"] >= m["avg_net_pct"] - 0.15 and p["avg_net_pct"] > 0)
    else:
        out["probe_ok"] = None
    sc = tournament.get("probe_scale_in") or {}
    out["scale_in"] = sc
    out["scale_in_adopt"] = bool(sc.get("n", 0) >= 30 and sc.get("t") is not None and sc["t"] >= 2.0 and (sc.get("mean") or 0) > 0)
    return out


# ── yönetici ────────────────────────────────────────────────────────────────────────────────────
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


class LearningGovernor:
    def __init__(self, path: Optional[str] = None):
        self.path = path or LP.PATH
        self.state: Dict[str, Any] = {"params": {}, "history": [], "health": [], "verdicts": {}, "updated": 0.0,
                                      "last_policy_change": 0.0, "rs_last_n": 0, "runs": 0}
        try:
            if os.path.exists(self.path):
                with open(self.path, "r", encoding="utf-8") as fh:
                    self.state.update(json.load(fh) or {})
        except Exception:
            pass

    def _apply(self, name: str, old: Any, new: Any, evidence: Dict[str, Any], now: float) -> None:
        self.state["params"][name] = new
        self.state["history"] = (self.state["history"] + [{"ts": now, "param": name, "old": old, "new": new, "evidence": evidence}])[-HISTORY_KEEP:]
        logger.info(f"🧠 [ÖĞRENME YÖNETİCİSİ] {name}: {old} -> {new} | {evidence.get('why')}")

    def run_once(self, arena: Any, tick_source: Optional[Callable[[], Dict[str, Any]]] = None, now: Optional[float] = None) -> Dict[str, Any]:
        now = now or time.time()
        params = self.state["params"]
        acc = arena.accuracy_report()
        tourn = acc.get("policy_tournament") or arena.policy_tournament()
        decisions: List[str] = []

        cur_pol = params.get("live_policy", DEFAULT_POLICY)
        if PINNED_LIVE_POLICY:                               # sabitlenmiş: yönetici politikayı DEĞİŞTİRMEZ (yalnız sabite geri getirir)
            new_pol = pinned_policy_action(cur_pol, PINNED_LIVE_POLICY)
            ev = {"current": cur_pol, "pinned": PINNED_LIVE_POLICY, "why": f"admin sabitlemesi: canlı politika {PINNED_LIVE_POLICY} (yarış sonucu yalnız raporlanır)"}
        else:
            new_pol, ev = choose_policy(cur_pol, [r["res"] for r in arena.pol_results[-300:]], now, float(self.state.get("last_policy_change", 0.0)))
        self.state["verdicts"]["policy"] = ev
        if new_pol:
            self._apply("live_policy", cur_pol, new_pol, ev, now)
            self.state["last_policy_change"] = now
            decisions.append(f"live_policy {cur_pol}->{new_pol}")

        cur_rs = float(params.get("rs_weight", 1.0))
        new_rs, ev, last_n = tune_rs_weight(cur_rs, acc.get("ranker_race") or {}, int(self.state.get("rs_last_n", 0)))
        self.state["verdicts"]["rs_weight"] = ev
        if new_rs is not None:
            self._apply("rs_weight", cur_rs, new_rs, ev, now)
            self.state["rs_last_n"] = last_n
            decisions.append(f"rs_weight {cur_rs}->{new_rs}")

        cur_ac = float(params.get("accel_scale", 1.0))
        new_ac, ev = tune_accel_scale(cur_ac, arena.closed_picks)
        self.state["verdicts"]["accel_scale"] = ev
        if new_ac is not None:
            self._apply("accel_scale", cur_ac, new_ac, ev, now)
            decisions.append(f"accel_scale {cur_ac}->{new_ac}")

        # ── TAHTA ÖĞRENİCİSİ (etiketlenmiş tahta anlık görüntüleri): hücre ayarı, çıkış çifti ölçekleri, DEVAM eşiği (arena kanıtı yetersizse) ──
        try:
            labels = _bl.board_learner.read_labels()
        except Exception as e:
            labels = []
            logger.warning(f"[TAHTA ÖĞRENİCİ] etiketler okunamadı: {e}")
        self._learn_board(labels, params, decisions, now)

        cur_cs = float(params.get("cont_slack", _fr.CONT_SLACK_DEFAULT))
        new_cs, ev = tune_cont_slack(cur_cs, arena.closed_picks)
        if new_cs is None and ev.get("why") == "yetersiz kanıt":
            new_cs, ev2 = tune_cont_slack(cur_cs, _bl.as_cont_rows(labels))
            ev2["src"] = "board_labels"
            ev = ev2
        self.state["verdicts"]["cont_slack"] = ev
        if new_cs is not None:
            self._apply("cont_slack", cur_cs, new_cs, ev, now)
            decisions.append(f"cont_slack {cur_cs}->{new_cs}")

        self.state["verdicts"]["probe"] = probe_verdict(acc, tourn)
        self.state["health"] = self.health(arena, tick_source, now)
        self.state["updated"] = now
        self.state["runs"] = int(self.state.get("runs", 0)) + 1
        try:
            _atomic_write(self.path, self.state)
            LP.invalidate()
        except Exception as e:
            logger.warning(f"[ÖĞRENME YÖNETİCİSİ] yazılamadı: {e}")
        return {"decisions": decisions, "health_failed": [h["name"] for h in self.state["health"] if not h["ok"]]}

    # ── Darwin evrim motoru kalp atışı ──────────────────────────────────────────────────────────
    @staticmethod
    def _evolution_engine() -> Any:
        """Yalnız ZATEN yüklü motoru döndürür (üretimde başlangıçta yüklenir). İçe aktarma yan etki yaratır (ilk başlatma sentezi, dosya yazımı)
        - bu yüzden burada asla yeni içe aktarma yapılmaz."""
        import sys
        mod = sys.modules.get("services.engine.darwin_evolution_engine")
        return getattr(mod, "darwin_evolution_engine", None) if mod else None

    def evolution_heartbeat(self, now: Optional[float] = None) -> Dict[str, Any]:
        """Darwin evrim motoru OLAYA BAĞLIYDI: 2 saatlik/2 MB tetik yalnız bir işlem kaydedilince ya da panel/özet çağrılınca kontrol ediliyordu
        (gece işlem yoksa ve panel kapalıysa saatlerce evrim durabilir). Bu kalp atışı kontrolü her döngüde yapar; sentez yalnız süre/veri koşulu
        gerçekten dolmuşsa çalışır (kontrol kendisi güvenlidir)."""
        now = now or time.time()
        eng = self._evolution_engine()
        hb: Dict[str, Any] = {"ts": now, "triggered": False, "engine": eng is not None}
        if eng is not None:
            try:
                hb["triggered"] = bool(eng.check_and_trigger_evolution_if_needed())
                hb["last_analysis_ts"] = float(eng.state.get("last_analysis_timestamp", 0) or 0)
                hb["generation"] = eng.state.get("generation")
            except Exception as e:
                hb["error"] = f"{type(e).__name__}: {e}"
                logger.warning(f"[EVRİM KALP ATIŞI] {e}")
        self.state["evolution_heartbeat"] = hb
        if hb["triggered"]:
            logger.info(f"🧬 [EVRİM KALP ATIŞI] süre/veri koşulu dolmuştu; Darwin sentezi tetiklendi (nesil {hb.get('generation')}).")
        return hb

    def _learn_board(self, labels: List[Dict[str, Any]], params: Dict[str, Any], decisions: List[str], now: float) -> None:
        """Hücre ayarı (cell_adj) ve çıkış çifti ölçekleri. Yetersiz kanıt: mevcut değer korunur (cell_adj hariç: kanıt değişince kendiliğinden güncellenir)."""
        adj, ev = _bl.learn_cells(labels)
        old = dict(params.get("cell_adj") or {})
        self.state["verdicts"]["cell_adj"] = {"n_labels": ev["n_labels"], "breakeven_pct": ev["breakeven_pct"], "active": adj, "cells": ev["cells"]}
        if adj != old:
            diff = {k: [old.get(k, 0.0), adj.get(k, 0.0)] for k in set(old) | set(adj) if old.get(k, 0.0) != adj.get(k, 0.0)}
            params["cell_adj"] = adj
            self.state["history"] = (self.state["history"] + [{"ts": now, "param": "cell_adj", "old": len(old), "new": len(adj),
                                                              "evidence": {"why": "hücre kanıtı değişti", "changed": diff}}])[-HISTORY_KEEP:]
            logger.info(f"🧠 [TAHTA ÖĞRENİCİ] hücre ayarı: {diff}")
            decisions.append(f"cell_adj {len(old)}->{len(adj)} hücre")
        cur_tp, cur_sl = float(params.get("exit_tp_scale", 1.0)), float(params.get("exit_sl_scale", 1.0))
        new, ev = learn_exit_scales_wrapper(labels, cur_tp, cur_sl)
        self.state["verdicts"]["exit_scales"] = ev
        if new:
            if new[0] != cur_tp:                      # yalnız DEĞİŞEN ölçek yazılır/loglanır ('1.0 -> 1.0' gürültüsü yok)
                self._apply("exit_tp_scale", cur_tp, new[0], ev, now)
            if new[1] != cur_sl:
                self._apply("exit_sl_scale", cur_sl, new[1], ev, now)
            decisions.append(f"exit_scales {cur_tp}/{cur_sl}->{new[0]}/{new[1]}")

    # ── kendi kendini denetleme ─────────────────────────────────────────────────────────────────
    def health(self, arena: Any, tick_source: Optional[Callable[[], Dict[str, Any]]], now: float) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []

        def add(name: str, ok: bool, detail: str) -> None:
            items.append({"name": name, "ok": bool(ok), "detail": detail})
        ticks: Dict[str, Any] = {}
        try:
            ticks = (tick_source() if tick_source else {}) or {}
        except Exception as e:
            add("tick_source", False, f"okunamadı: {e}")
        try:
            from services.engine import rank_bridge
            fresh = rank_bridge.is_fresh(300.0)
            add("rank_bridge_fresh", fresh or not ticks, "taze" if fresh else "bayat/boş (canlı matris hesaplanmıyor olabilir)")
        except Exception as e:
            fresh = False
            add("rank_bridge_fresh", False, str(e))
        if ticks:
            crypto = [t for t in ticks.values() if isinstance(t, dict) and str(t.get("market")).upper() == "CRYPTO"]
            with_mtf = [t for t in crypto if (t.get("mtf") or {}).get("chg_4h") is not None]
            share = len(with_mtf) / len(crypto) if crypto else 1.0
            add("tick_mtf_coverage", share >= 0.5, f"kripto tick'lerinin %{round(100 * share)}'inde 4s değişim var ({len(with_mtf)}/{len(crypto)})")
            age = now - float(arena.state.get("last_cycle_ts", 0) or 0)
            add("arena_cycle_recent", age < 3 * 3600 or not arena.state.get("last_cycle_ts"), f"son dalga {round(age / 60)} dk önce")
        stuck = [cid for cid, m in arena.cycle_ctx.items() if now - float(m.get("ts", 0)) > 6 * 3600]
        add("audit_not_stuck", not stuck, f"{len(stuck)} dalga 6 sa'ten uzun denetlenmedi" if stuck else "denetim akışı sağlıklı")
        old_races = [k for k, m in arena.race_meta.items() if now - float(m.get("t0", 0)) > 4 * 3600]
        add("races_not_stuck", not old_races, f"{len(old_races)} politika yarışı 4 sa'ten uzun açık" if old_races else "yarış akışı sağlıklı")
        try:
            from services.engine import early_signal
            cov = early_signal.squeeze_tracker.coverage()
            add("squeeze_history", cov["symbols"] > 0 or not ticks, f"{cov['ready']}/{cov['symbols']} sembolde yeterli geçmiş")
        except Exception as e:
            add("squeeze_history", False, str(e))
        eng = self._evolution_engine()
        if eng is not None:
            try:
                last = float(eng.state.get("last_analysis_timestamp", 0) or 0)
                age_h = (now - last) / 3600.0 if last else None
                add("darwin_evolution_recent", age_h is not None and age_h < 3.0,
                    f"son Darwin sentezi {age_h:.1f} sa önce (nesil {eng.state.get('generation')})" if age_h is not None else "hiç sentez yapılmamış")
            except Exception as e:
                add("darwin_evolution_recent", False, str(e))
        try:
            snap = _bl.board_learner.snap_path
            age = now - os.path.getmtime(snap) if os.path.exists(snap) else None
            add("board_recorder_fresh", (age is not None and age < 1200) or not ticks, "tahta kaydı yok" if age is None else f"son kayıt {round(age / 60)} dk önce")
            st = _bl.board_learner.state
            lag = now - float(st.get("last_run", 0) or 0)
            add("board_learner_running", lag < 3 * 3600 or age is None, f"son toplama {round(lag / 60)} dk önce; etiket={st.get('labeled', 0)}, hata={st.get('failed', 0)}")
        except Exception as e:
            add("board_learner_running", False, str(e))
        try:
            from services.engine import wall_cache
            cov = wall_cache.wall_cache.coverage()
            add("wall_cache", cov["with_data"] > 0 or not ticks, f"{cov['with_data']}/{cov['symbols']} sembolde 48 sa tepe verisi")
        except Exception as e:
            add("wall_cache", False, str(e))
        prev = {h["name"]: h["ok"] for h in self.state.get("health", [])}
        for it in items:
            if not it["ok"] and prev.get(it["name"], True):
                logger.warning(f"🩺 [ÖZ-DENETİM] {it['name']} BOZULDU: {it['detail']}")
            elif it["ok"] and prev.get(it["name"]) is False:
                logger.info(f"🩺 [ÖZ-DENETİM] {it['name']} düzeldi.")
        return items

    async def run_loop(self, arena: Any, tick_source: Optional[Callable[[], Dict[str, Any]]] = None, interval: float = INTERVAL_S) -> None:
        logger.info("🧠 [ÖĞRENME YÖNETİCİSİ] otonom denetim/yarıştırma/ayarlama döngüsü başladı (elle tetikleme gerektirmez).")
        await asyncio.sleep(120)
        while True:
            try:
                await asyncio.to_thread(self.evolution_heartbeat)      # sentez ağır olabilir: olay döngüsünü bloklamasın
            except Exception as e:
                logger.error(f"[ÖĞRENME YÖNETİCİSİ] evrim kalp atışı hatası: {e}")
            try:
                try:                      # ağ gerektiren etiketleme olay döngüsünü bloklamasın: iş parçacığında
                    cres = await asyncio.to_thread(_bl.board_learner.collect)
                    if cres.get("labeled") or cres.get("failed"):
                        logger.info(f"🏷️ [TAHTA ÖĞRENİCİ] etiketlendi={cres.get('labeled')} seyreltilen={cres.get('skipped_thin')} başarısız={cres.get('failed')}")
                except Exception as ce:
                    logger.warning(f"[TAHTA ÖĞRENİCİ] toplama hatası: {ce}")
                self.run_once(arena, tick_source)
            except Exception as e:
                logger.error(f"[ÖĞRENME YÖNETİCİSİ] döngü hatası: {e}")
            await asyncio.sleep(interval)


learning_governor = LearningGovernor()
