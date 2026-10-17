"""
BİLGİ MERKEZİ — admin'in "bu ne, neden böyle, şu an ne durumda?" sorularına tek pencere (17 Eki 2026)
====================================================================================================
Üç parça, hepsi GERÇEK kaynaktan:
  * Kavramlar: kilit modüllerin kendi açıklama metinleri (docstring), dosya okunarak (içe aktarma yok, yan etki yok). Kod değişince metin de değişir.
  * Ayarlar: core/config.py'deki önemli ayarların CANLI değerleri + satırdaki açıklama yorumu.
  * Canlı özet: işlem modu, BTC rejimi (davranış atlası), veri akışı, açık gerçek pozisyonlar, bekleyen kararlar, ölçek kolları hükmü.
Uydurma metin yok: okunamayan parça boş döner.
"""
from __future__ import annotations

import ast
import os
import re
import time
from typing import Any, Dict, List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# (dosya, başlık, kategori) — admin'in en çok sorduğu kavramlar
CONCEPTS = [
    ("services/engine/profit_insights.py", "Kâr teşhisi (şelale, huni, kanıt sayacı)", "Kâr"),
    ("services/engine/scale_arms.py", "Ölçek & giriş kolları (arena yeniden oynatma)", "Kâr"),
    ("services/engine/asset_advisor.py", "Varlık danışmanı (SL/TP önerisi, AL/BEKLE/ALMA)", "Kâr"),
    ("services/engine/opportunity_pipeline.py", "Fırsat olgunlaşma hattı (alıma yakınlık, eksik koşul)", "Seçim"),
    ("services/engine/runway_lab.py", "Yol laboratuvarı ve radarı (≥%4 erken teşhis Ar-Ge'si)", "Kâr"),
    ("services/engine/behavior_atlas.py", "Davranış atlası ve olasılık alanı", "Seçim"),
    ("services/engine/dynamic_bands.py", "Dinamik bant (varlığa göre eşik ölçeği)", "Seçim"),
    ("services/engine/chase_filter.py", "Kovalama filtresi", "Seçim"),
    ("services/engine/fair_rank.py", "Adil sıralama", "Seçim"),
    ("services/engine/early_signal.py", "Erken sinyal ve piyasa yönü (tape)", "Seçim"),
    ("services/engine/wall_cache.py", "Salınım duvarı (48 sa direnç)", "Seçim"),
    ("services/engine/whale_wick_detector.py", "Balina iğnesi radarı", "Risk"),
    ("services/engine/loss_guard.py", "Kayıp sigortası", "Risk"),
    ("services/engine/tr_live_gate.py", "Binance TR gerçek giriş kapısı", "Risk"),
    ("services/broker/tr_backup_stop.py", "TR yedek borsa stopu", "Risk"),
    ("services/engine/darwin_arena_rotation.py", "Darwin gölge arena", "Öğrenme"),
    ("services/engine/darwin_journal.py", "Darwin Ar-Ge günlüğü", "Öğrenme"),
    ("services/engine/scenario_playbook.py", "Senaryo oyun kitabı", "Öğrenme"),
    ("services/engine/feed_health.py", "Veri akışı sağlığı", "Altyapı"),
    ("services/engine/pending_decisions.py", "Onay bekleyen kararlar", "Altyapı"),
    ("tools/env_guard.py", ".env bekçisi", "Altyapı"),
]

# Admin için önemli ayarlar (değer canlı okunur; açıklama config.py satır yorumundan)
SETTINGS = ["trading_mode", "tr_live_entries", "tr_live_budget_try", "tr_live_max_positions", "tr_live_min_net_tp_pct",
            "tr_live_max_single_pct", "tr_backup_stop_enabled", "tr_backup_stop_buffer_pct", "tr_time_stop_hours",
            "tr_maker_entry", "tr_maker_wait_s", "crypto_round_trip_cost_pct", "stock_round_trip_cost_pct",
            "nasdaq_fresh_enabled", "shadow_total_max", "current_risk_mode"]


def docstring(rel: str, max_chars: int = 4000) -> Optional[str]:
    try:
        with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
            d = ast.get_docstring(ast.parse(f.read()))
        if not d:
            return None
        return d if len(d) <= max_chars else d[:max_chars].rsplit("\n", 1)[0] + "\n…"
    except Exception:
        return None


def concepts() -> List[Dict[str, Any]]:
    out = []
    for rel, title, cat in CONCEPTS:
        d = docstring(rel)
        if d:
            out.append({"id": os.path.basename(rel)[:-3], "title": title, "category": cat, "source": rel, "body": d})
    return out


_COMMENT = re.compile(r"^\s*(\w+)\s*:\s*[^=]+=\s*([^#]+?)\s*(?:#\s*(.*))?$")


def setting_comments(path: Optional[str] = None) -> Dict[str, str]:
    """config.py'de 'ad: tip = değer  # açıklama' satırlarından açıklamalar; satır yorumu yoksa hemen üstündeki yorum bloğu."""
    out: Dict[str, str] = {}
    try:
        lines = open(path or os.path.join(ROOT, "core", "config.py"), encoding="utf-8").read().splitlines()
    except Exception:
        return out
    above: List[str] = []
    for ln in lines:
        s = ln.strip()
        if s.startswith("#"):
            above.append(s.lstrip("# ").strip())
            continue
        m = _COMMENT.match(ln)
        if m:
            out[m.group(1)] = (m.group(3) or " ".join(above)).strip()
        above = [] if s else above
    return out


def settings_view() -> List[Dict[str, Any]]:
    try:
        from core.config import settings
    except Exception:
        return []
    com = setting_comments()
    rows = []
    for k in SETTINGS:
        if hasattr(settings, k):
            v = getattr(settings, k)
            rows.append({"name": k, "value": v if isinstance(v, (int, float, bool, str)) or v is None else str(v), "note": com.get(k, "")})
    return rows


def live_view() -> Dict[str, Any]:
    out: Dict[str, Any] = {"ts": round(time.time())}
    try:
        from core.config import settings
        out["trading_mode"] = settings.trading_mode
    except Exception:
        pass
    try:
        from services.engine.behavior_atlas import behavior_atlas
        sm = behavior_atlas.summary()
        out["regime"] = {"now": sm.get("regime_now"), "symbols": sm.get("symbols"), "asof": sm.get("ts"),
                         "veto_enforced": sm.get("veto_enforced"), "collapsed": len(sm.get("collapsed_now") or [])}
    except Exception:
        out["regime"] = None
    try:
        from services.engine import profit_insights as _pi
        s = _pi.cached_snapshot()
        out["feed"] = _pi.feed_text(s.get("feed_health"))
        out["real_positions"] = s.get("real_positions") or []
        dec = s.get("decisions") or []
        out["decisions_open"] = [{"title": d["title"], "status": d["status"], "real_money": d.get("real_money")}
                                 for d in dec if d.get("status") in ("BEKLİYOR", "ERTELENDİ")]
        out["decisions_applied"] = [{"title": d["title"], "what": (d.get("applied") or {}).get("what")} for d in dec if d.get("status") == "UYGULANDI"]
        w = s.get("waterfall_arena") or {}
        out["arena"] = {k: w.get(k) for k in ("n", "gross_avg_pct", "cost_avg_pct", "net_avg_pct", "verdict")} if w.get("n") else None
        sa = s.get("scale_arms") or {}
        out["arms"] = [{"id": a["id"], "label": a["label"], "n": (a.get("all") or {}).get("n"), "net": (a.get("all") or {}).get("net_mean"),
                        "t": (a.get("all") or {}).get("t"), "candidate": a.get("candidate")} for a in sa.get("arms") or []]
        out["cost_source"] = (s.get("cost_source") or {}).get("kind")
    except Exception:
        pass
    return out


def snapshot() -> Dict[str, Any]:
    return {"live": live_view(), "settings": settings_view(), "concepts": concepts()}
