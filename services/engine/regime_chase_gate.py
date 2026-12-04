"""
REJİME DUYARLI KOVALAMA KAPISI — "yükselmiş / ısınmış / geç" kripto adayı yalnız KANITLI rejimlerde podyumdan çıkarır (4 Ara 2026)
==================================================================================================================================
Kanıt (Darwin arena, 23 Eki - 25 Kas 2026, 7.106 kapanan kripto seçimi, net = maliyet dahil):
  Kural K: 24s değişim > %1.5  VEYA  RSI > 55  VEYA  geç-kalma bayrağı (is_late_fomo / late_override / late)
  * Tüm veri: K'ye uyanlar net -0.54, uymayanlar -0.45 (pay %34). Zaman dilimi 4'e bölününce fark 3/4 dilimde negatif.
  * Rejime göre (her rejim kendi içinde ikiye bölündü, iki yarı ayrı ayrı):
      MEGA_BULL       n=1341  fark -0.25 / -0.22   -> iki yarıda da tutarlı     => ZORLA
      CHOPPY_WHIPSAW  n=1050  fark -0.35 / -0.09   -> iki yarıda da aynı yön    => ZORLA
      TRENDING_BULL   n=783   fark -0.16 / +0.23   -> tutarsız                  => yalnız GÖZLEM
      PANIC_CRASH     n=3865  fark  0.00 / +0.00   -> etkisiz                   => yalnız GÖZLEM
  Tek tek bileşenler (24s>%1.5, RSI>55, geç) dört zaman diliminin dördünde de kalanlardan kötü.
  Büyüklük gidiş-dönüş maliyetinin (~%0.40) yarısı kadar: bu bir KÂR kuralı değil, kayıp azaltıcı negatif filtredir.

Aynı çalışmada REDDEDİLEN fikirler (uygulanmadı, kayıt için):
  * Sembol karantinası (son 30 işlem neti < -0.5): kalanlardan 3/4 dilimde DAHA İYİ çıktı (darwin_arena_rotation kanıt kapısıyla tutarlı).
  * PANIC_CRASH rejiminde girişi kesmek: bu rejimdeki seçimler diğer rejimlerden daha az kötü (-0.43 vs -0.54).
  * 15. dakika teyitli giriş (+%0.3 sonra gir): kalan yol net -0.42, iyileşme yok.

Mod (ortam değişkeni REGIME_CHASE_GATE): auto (varsayılan: yalnız ENFORCE_REGIMES) | all (her rejim) | off (yalnız işaretle).
Satır her durumda 'regime_chase' alanıyla işaretlenir; arena/board kayıtları bu alanla etkiyi ölçmeye devam eder.
Yeniden doğrulama: tools/regime_chase_report.py (VPS'teki data/darwin_arena_closed.jsonl üzerinde aynı testi yeniden koşar).
"""
from __future__ import annotations

import os
from typing import Any, Dict, Iterable, List, Optional

CHG24_MAX = 1.5
RSI_MAX = 55.0
ENFORCE_REGIMES = frozenset({"MEGA_BULL", "CHOPPY_WHIPSAW"})


def _f(v: Any) -> Optional[float]:
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def mode() -> str:
    m = str(os.getenv("REGIME_CHASE_GATE", "auto")).strip().lower()
    return m if m in ("auto", "all", "off") else "auto"


def current_regime() -> str:
    try:
        from services.engine.autonomous_council import autonomous_council
        return str(autonomous_council.current_state.get("active_regime", "") or "").upper()
    except Exception:
        return ""


def chase_reasons(m: Dict[str, Any]) -> List[str]:
    """Satırın kovalama nedenleri (ölçülmemiş alan neden üretmez)."""
    out = []
    chg = _f(m.get("change_pct"))
    if chg is not None and chg > CHG24_MAX:
        out.append(f"24s %{chg:+.1f}")
    rsi = _f(m.get("rsi_mtf", m.get("rsi")))
    if rsi is not None and rsi > RSI_MAX:
        out.append(f"RSI {rsi:.0f}")
    if m.get("is_late_fomo") or m.get("late_override") or m.get("was_late") or m.get("late"):
        out.append("geç")
    return out


def enforced_in(regime: str, gate_mode: Optional[str] = None) -> bool:
    gm = gate_mode or mode()
    if gm == "off":
        return False
    if gm == "all":
        return True
    return str(regime or "").upper() in ENFORCE_REGIMES


def apply(rows: Iterable[Dict[str, Any]], regime: Optional[str] = None, gate_mode: Optional[str] = None) -> int:
    """Kripto satırlarını işaretler; zorlanan rejimde podyum-uygun olanı podyumdan çıkarır. Dönen: çıkarılan sayısı."""
    reg = (regime if regime is not None else current_regime()).upper()
    enforce = enforced_in(reg, gate_mode)
    n = 0
    for m in rows:
        if str(m.get("market") or "").upper() != "CRYPTO" or m.get("is_reversal"):
            continue
        why = chase_reasons(m)
        m["regime_chase"] = bool(why)
        if not why:
            continue
        m["regime_chase_why"] = why
        if enforce and m.get("podium_eligible"):
            m["podium_eligible"] = False
            if m.get("flash_priority"):
                m["flash_priority"] = False
                m["flash_vetoed"] = True
                m.pop("flash_override", None)
            m["reason"] = f"🧭 REJİM KOVALAMA KAPISI ({reg}: {', '.join(why)}) | " + str(m.get("reason") or "")
            n += 1
    return n


def evaluate(closed: List[Dict[str, Any]], min_n: int = 300) -> Dict[str, Any]:
    """Arena kapanışlarında kuralı rejim bazında yeniden sınar: her rejim zamanla ikiye bölünür, iki yarıdaki
    (kurala uyan - uymayan) net farkı. İki yarıda da negatifse 'destekleniyor'."""
    rows = []
    for r in closed:
        if str(r.get("group")) != "CRYPTO":
            continue
        net, ts = _f(r.get("net_pct")), _f(r.get("opened_ts"))
        if net is None or ts is None:
            continue
        ctx = r.get("ctx") or {}
        row = {"change_pct": ctx.get("chg_24h"), "rsi": ctx.get("rsi"), "late": r.get("late") or r.get("late_override")}
        reg = str((r.get("council") or {}).get("regime") or "").upper()
        rows.append((reg, ts, net, bool(chase_reasons(row))))
    out: Dict[str, Any] = {}
    for reg in sorted({x[0] for x in rows}):
        g = sorted((x for x in rows if x[0] == reg), key=lambda x: x[1])
        if len(g) < min_n:
            continue
        half = len(g) // 2
        diffs = []
        for part in (g[:half], g[half:]):
            a = [x[2] for x in part if x[3]]
            b = [x[2] for x in part if not x[3]]
            diffs.append(round(sum(a) / len(a) - sum(b) / len(b), 3) if len(a) >= 20 and b else None)
        out[reg] = {"n": len(g), "diff_halves": diffs,
                    "supported": all(d is not None and d < 0 for d in diffs),
                    "enforced_now": reg in ENFORCE_REGIMES}
    return out
