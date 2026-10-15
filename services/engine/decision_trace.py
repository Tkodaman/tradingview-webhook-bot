"""
KARAR İZİ — "Bu varlık neden bu sırada / neden alınmadı?" sorusunun DETERMİNİSTİK cevabı
========================================================================================
Admin panelden ya da Co-Pilot'tan bir varlığı sorduğunda cevap LLM'in tahmininden değil, canlı matris satırının kendisinden
üretilir: puan dökümü (hangi etken kaç puan), rütbe/faz, açık-kapalı kapılar, elenme nedenleri ve veri tazeliği.
Kural: satırda olmayan alan cümleye girmez (uydurma yok). Saf mantık; ağ/IO yok.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

PART_LABELS = {
    "mtf_evidence": "Çok zaman dilimli kanıt (MTF)", "rsi_momentum": "RSI", "volume_cmf": "Hacim + para akışı (CMF)",
    "technical": "Teknik (ADX/Stoch/SuperTrend/konum)", "price_change": "Günlük değişim", "ml_history": "ML geçmişi",
    "data_quality": "Veri kalitesi", "state_bonus": "Faz bonusu/cezası", "darwin": "Darwin arena", "rel_strength": "Rölatif güç (4s)",
    "persist": "Kalıcılık", "cell": "Öğrenilmiş hücre puanı", "mtf_trigger": "Muazzam tetik", "news_pts": "Sembol haberi",
}
TIER_LABELS = {-1: "veri bloklu (yarış dışı)", 0: "elenmiş (düşüş/tuzak)", 1: "izleme (podyum dışı)", 2: "podyum adayı",
               3: "erken kırılım", 4: "VCP sıkışma (en üst)"}


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
        return f if f == f else None
    except (TypeError, ValueError):
        return None


def explain(row: Dict[str, Any], rank: Optional[int] = None, market_size: Optional[int] = None) -> Dict[str, Any]:
    """Matris satırından karar izi. Dönen: {symbol, headline, lines[], parts[], gates[], blockers[]}."""
    sym = row.get("symbol", "?")
    tier = int(row.get("tier", 0) or 0)
    conf = _num(row.get("confidence_score"))
    phase = row.get("momentum_phase") or "?"
    gate = row.get("decision_gate") or "?"
    bd = row.get("score_breakdown") or {}

    parts = []
    for k, lab in PART_LABELS.items():
        v = _num(bd.get(k))
        if v is not None and abs(v) >= 0.05:
            parts.append({"key": k, "label": lab, "pts": round(v, 2)})
    parts.sort(key=lambda p: -abs(p["pts"]))

    gates: List[Dict[str, Any]] = []
    blockers: List[str] = []

    def g(name: str, ok: Optional[bool], detail: str) -> None:
        if ok is None:
            return
        gates.append({"name": name, "ok": bool(ok), "detail": detail})
        if not ok:
            blockers.append(f"{name}: {detail}")

    g("Veri", gate != "DATA_BLOCKED", "tam" if gate != "DATA_BLOCKED" else "eksik: " + (", ".join(row.get("missing_fields") or []) or "bayat"))
    if gate == "BLOCKED":
        g("Tuzak", False, "taker satış baskın (dağıtım)")
    if row.get("tape") is not None:
        g("Piyasa yönü", not row.get("tape_block"), f"{row.get('tape')}" + (f", rölatif güç {row.get('rs_4h')}" if row.get("rs_4h") is not None else ""))
    acc = row.get("accel") or []
    g("İvme (geç kalma)", not acc, "aşırı değil" if not acc else "aşıldı: " + ", ".join(acc))
    if row.get("is_late_fomo") is not None:
        g("Geç kalma kapısı", not row.get("is_late_fomo") or phase == "CONTINUATION",
          "geçti" if not row.get("is_late_fomo") else ("DEVAM momentumu olarak kabul" if phase == "CONTINUATION" else "yükselmiş/tepeye yakın"))
    for cf in row.get("cont_fail") or []:
        blockers.append(f"DEVAM şartı: {cf.get('text')}")
    lg = row.get("loss_guard") or {}
    if lg.get("mode"):
        g("Kayıp koruması", lg.get("mode") != "PROBE", f"mod {lg.get('mode')}" + (f" ({lg.get('why')})" if lg.get("why") else ""))
    if row.get("runway_real") is not None:
        g("Gerçek yol", _num(row.get("runway_real")) >= 3.0, f"%{_num(row.get('runway_real')):.1f}" + (" (duvar kırılım denemesi)" if row.get("breakout_try") else ""))

    lines = []
    pos = f"#{rank}" + (f"/{market_size}" if market_size else "") if rank else "sıra bilinmiyor"
    lines.append(f"{sym} {pos} — {TIER_LABELS.get(tier, f'rütbe {tier}')}, faz {phase}" + (f", güven %{conf:.1f}" if conf is not None else "") + ".")
    if parts:
        top = parts[:4]
        lines.append("Puanı en çok etkileyenler: " + "; ".join(f"{p['label']} {p['pts']:+.1f}" for p in top) + ".")
    if tier >= 2 and not blockers:
        lines.append("Podyum şartlarının hepsi geçti; giriş kararı ayrıca kota, kayıp koruması ve son kural kontrolüne bağlı.")
    elif blockers:
        lines.append("Podyumu/girişi engelleyenler: " + " | ".join(blockers[:5]) + ".")
    else:
        lines.append(f"Rütbe {tier}: podyum eşiği (2) altında; engelleyen tek bir kapı yok, kanıt toplamı yetersiz.")
    vr, chg, rsi = _num(row.get("volume_ratio")), _num(row.get("change_pct")), _num(row.get("rsi"))
    facts = [f"gün %{chg:+.2f}" if chg is not None else None, f"RSI {rsi:.1f}" if rsi is not None else None,
             f"hacim {vr:.2f}x" if vr is not None else "hacim ölçülemedi"]
    if row.get("data_delay_s"):
        facts.append(f"akış {int(row['data_delay_s']) // 60} dk gecikmeli")
    sp, npl = _num(row.get("social_pulse")), _num(row.get("news_pulse"))
    if sp is not None or npl is not None:
        facts.append("nabız " + ", ".join(x for x in (f"sosyal {sp:+.2f}" if sp is not None else None,
                                                    f"haber {npl:+.2f}" if npl is not None else None) if x) + " (gözlem, puana etkisiz)")
    lines.append("Veri: " + ", ".join(f for f in facts if f) + ".")
    return {"symbol": sym, "headline": lines[0], "lines": lines, "parts": parts, "gates": gates, "blockers": blockers,
            "tier": tier, "phase": phase, "confidence": conf}


def find_row(matrix: List[Dict[str, Any]], symbol: str) -> Optional[Dict[str, Any]]:
    s = str(symbol or "").upper().replace("BINANCE:", "").replace("BIST:", "").replace("NASDAQ:", "")
    for r in matrix or []:
        rs = str(r.get("symbol", "")).upper()
        if rs == s or rs == s + "USDT":
            return r
    return None


def explain_from_cache(data: Optional[Dict[str, Any]], symbol: str) -> Optional[Dict[str, Any]]:
    """live-matrix önbelleğinden: satırı bul, kendi piyasasındaki sırasını hesapla, izi üret."""
    if not data:
        return None
    row = find_row(data.get("matrix") or [], symbol)
    if row is None:
        return None
    grp = (data.get("grouped") or {}).get(row.get("market")) or []
    rank = next((i + 1 for i, r in enumerate(grp) if r.get("symbol") == row.get("symbol")), None)
    return explain(row, rank, len(grp) or None)
