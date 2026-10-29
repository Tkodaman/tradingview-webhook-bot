"""KULLANICI EMRİ KORUMASI — kullanıcı kararı 29 Eki 2026.

Gerçek Binance TR varlığında kullanıcının borsada KENDİ açık satış emri (elle girilen TP) varsa bot o varlığı SATMAZ:
yazılım SL / iz süren stop / zaman stopu vb. tetiklense bile kapatma denemez, piyasa satışı yapmaz, yedek borsa stopu koymaz.
Varlık "kullanıcı yönetiminde" (user_managed) işaretlenir ve KALICIDIR: kullanıcı emrini iptal etse de bot hemen satmaz;
varlık yalnız izlenir, panelde uyarı görünür (kullanıcının seçtiği davranış).

Olay (29 Eki): RENDER/ALGO/ICP elle alınmış, kullanıcı borsada limit TP girmişti; bot yazılım stopuyla ~978 kez satmayı denedi
(coinler emirde kilitli olduğu için satamadı). Kullanıcı emri iptal etseydi bot o anda piyasa fiyatından satacaktı.

İstisnalar (kapı UYGULANMAZ):
  * MANUAL_* — kullanıcının panelden "Kapat" demesi (açık talep)
  * borsada ZATEN gerçekleşmiş kapanış kayıtları (CLOSED_OFFLINE_SYNC, CLOSED_BY_BROKER_TP_SL_OR_MANUAL, CLOSED_SL_BORSA)
Saf fonksiyonlar test edilir; borsa okuması çağıranın işidir.
"""
from typing import Any, Dict, Iterable, List, Optional

EXEMPT_REASONS = frozenset({"CLOSED_OFFLINE_SYNC", "CLOSED_BY_BROKER_TP_SL_OR_MANUAL", "CLOSED_SL_BORSA"})
VANISH_STRIKES = 2          # art arda bu kadar DOĞRULANMIŞ hesap okumasında bakiye yoksa kayıt "borsada satıldı" kapanır
VANISH_FRAC = 0.02          # borsadaki miktar kayıt miktarının bu oranından azsa "yok" sayılır (toz)


def is_real_tr(pos: Any) -> bool:
    return (str(getattr(pos, "market", "")).upper() == "CRYPTO"
            and not bool(getattr(pos, "is_paper", False))
            and not str(getattr(pos, "id", "")).startswith("SHADOW")
            and str(getattr(pos, "side", "BUY")).upper() == "BUY"
            and (bool(getattr(pos, "is_binance_tr", False)) or bool(getattr(pos, "tr_live", False))
                 or str(getattr(pos, "id", "")).startswith("binance_tr_")))


def applies(pos: Any, reason: str) -> bool:
    """Bu kapatma isteği kullanıcı emri korumasından geçmeli mi?"""
    r = str(reason or "")
    return is_real_tr(pos) and r not in EXEMPT_REASONS and not r.upper().startswith("MANUAL")


def user_sell_orders(orders: Iterable[Dict[str, Any]], backup_order_id: Optional[Any] = None) -> List[Dict[str, Any]]:
    """Borsadaki açık emirlerden KULLANICININ satış emirleri (botun yedek stop emri hariç). Binance TR: side 1 = SATIŞ."""
    out = []
    bid = str(backup_order_id) if backup_order_id not in (None, "", 0) else None
    for o in orders or []:
        if str(o.get("side")) not in ("1", "SELL"):
            continue
        if bid is not None and str(o.get("orderId")) == bid:
            continue
        out.append({"order_id": str(o.get("orderId")), "price": float(o.get("price") or 0.0),
                    "qty": float(o.get("origQty") or 0.0), "filled": float(o.get("executedQty") or 0.0)})
    return out


def vanished(record_qty: float, exchange_qty: float) -> bool:
    return float(exchange_qty) < max(1e-8, VANISH_FRAC * float(record_qty or 0.0))


def exit_price_for_vanished(pos: Any, fallback: float) -> float:
    """Kullanıcı emriyle satıldığı varsayılan kaydın çıkış fiyatı: son görülen kullanıcı satış emrinin fiyatı, yoksa son fiyat."""
    prices = [float(o.get("price") or 0.0) for o in (getattr(pos, "user_orders", None) or []) if float(o.get("price") or 0.0) > 0]
    return max(prices) if prices else float(fallback or 0.0)
