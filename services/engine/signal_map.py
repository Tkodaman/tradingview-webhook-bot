"""
SİNYAL HARİTASI — botun birbirinden bağımsız üç 'fırsat' tanımını tek yerde adlandırır (18 Eki 2026)
====================================================================================================
Bot şu an üç ayrı mantıkla fırsat işaretliyor ve birbirlerinden haberleri yoktu:
  MUAZZAM  Telegram/akış uyarısı (tradingview_live_client): hacim >= 3.0x, XR (taker alış/satış) >= 1.20, gün içi değişim > 0 (+ $ hacim tabanı).
  FLASH    auto_runner FLASH IMPULSE / flash_lane: hacim >= 1.8x, kurumsal onay (CMF >= 0.04 ya da XR >= 1.10), RSI <= 72, iğne <= %2.5, 1 sa yeşil.
  PODYUM   router (DYL) ana podyumu: podyuma uygun ve 'geç kalınmış' değil.
Bu modül yalnız sınıflandırır (emir/eşik yok). Hem canlı matris satırı hem tahta kaydı alan adlarını okur. MUAZZAM burada $ hacim tabanı olmadan
(satırda yok) yaklaşık tanımlanır: ölçüm amaçlıdır.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from services.engine.flash_lane import is_flash_row, _num

MUAZZAM_VOL, MUAZZAM_XR = 3.0, 1.20


def is_muazzam_row(row: Dict[str, Any]) -> bool:
    vol, xr, chg = _num(row, "volume_ratio", "vol"), _num(row, "xray_ratio", "xr"), _num(row, "change_pct", "chg")
    if None in (vol, xr, chg):
        return False
    return vol >= MUAZZAM_VOL and xr >= MUAZZAM_XR and chg > 0.0


def is_podium_row(row: Dict[str, Any]) -> bool:
    """KLASİK podyum (flash önceliğiyle sonradan alınanlar sayılmaz): ölçümde 'yalnız-podyum' ile 'flash' karışmasın."""
    if "classic_podium" in row:
        return bool(row.get("classic_podium"))
    pod = row.get("podium_eligible") if "podium_eligible" in row else row.get("podium")
    late = row.get("is_late_fomo") if "is_late_fomo" in row else row.get("late")
    return bool(pod) and not late


def signals_of(row: Dict[str, Any]) -> List[str]:
    s: List[str] = []
    if is_muazzam_row(row):
        s.append("MUAZZAM")
    if row.get("is_flash") if "is_flash" in row else is_flash_row(row):
        s.append("FLASH")
    if is_podium_row(row):
        s.append("PODYUM")
    return s


def context_text(row: Optional[Dict[str, Any]]) -> str:
    """Bir uyarının yanına: DİĞER sinyallerin o andaki durumu (köprü satırından). Satır yoksa karşılaştırılamadığı açıkça yazılır."""
    if not row:
        return "DYL satırı yok/bayat: diğer sinyallerle karşılaştırılamadı."
    from services.engine.flash_lane import why_not_podium
    rk = row.get("rank_index")
    dyl = (f"DYL ana podyuma uygun (sıra {rk})" if is_podium_row(row)
           else f"DYL ana podyumda değil (sıra {rk}): {why_not_podium(row)}")
    parts = [dyl, "Flash: " + ("evet" if row.get("is_flash") else "hayır")]
    if row.get("momentum_phase"):
        parts.append(f"faz {row['momentum_phase']}")
    rw = _num(row, "runway_real")
    if rw is not None:
        parts.append(f"yol %{rw:.1f}")
    if row.get("decision_gate"):
        parts.append(f"kapı {row['decision_gate']}")
    return " | ".join(parts)


def combo_of(row: Dict[str, Any]) -> str:
    return "+".join(signals_of(row)) or "sinyal yok"
