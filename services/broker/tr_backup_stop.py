"""
Binance TR YEDEK (borsa tarafı) stop emri — kullanıcı kararı 2026-10-16.

Neden: Binance TR'de OCO yok; çıkışı bot yönetir. Bot/VPS/ağ düşerse gerçek pozisyon korumasız kalır. Bu modül her gerçek TR
pozisyonu için borsaya bir STOP_LOSS (tetiklenince PİYASA) satış emri koyar: botun SL'sinin tampon kadar ALTINDA.
  * Normalde önce botun kendi SL'si tetiklenir; bot satmadan ÖNCE yedek emri iptal eder (yoksa coinler emirde kilitli
    kalır ve satış 'serbest bakiye yok' diye askıda kalırdı).
  * Bot SL'yi taşıdıkça (başa-baş, iz sürücü, kâr kilidi) yedek emir histerezisle yeniden kurulur.
  * Yedek emir borsada dolarsa (bot düşmüştü) pozisyon yerelde GERÇEK dolum fiyatıyla kapanır (CLOSED_SL_BORSA).
STOP_LIMIT değil STOP_LOSS (piyasa) seçildi: çöküşte limit fiyatın altına kayan bir piyasada limit emir dolmadan asılı kalır.

Karar mantığı SAF fonksiyonlardadır (desired_stop / plan): borsaya bağımlı değildir, test edilir.
"""
from __future__ import annotations

import time
from decimal import Decimal, ROUND_DOWN
from typing import Any, Dict, Optional

from core.logger import logger

OPEN_STATES = ("NEW", "PARTIALLY_FILLED", "SYSTEM_PROCESSING")
DONE_STATES = ("FILLED", "CANCELED", "REJECTED", "EXPIRED")
REPLACE_MIN_PCT = 0.2        # yeni stop eskisinden en az %0.2 (ve 1 adım) farklı değilse emir yenilenmez (borsayı boğmamak için)
REPLACE_COOLDOWN_S = 60.0    # aynı pozisyonda iki yenileme arası en az süre
MIN_STOP_RATIO = 0.70        # stop canlı fiyatın %70'inden aşağı konmaz (borsa PERCENT_PRICE filtresi askMultiplierDown 0.7)


def floor_to(value: float, step: float) -> float:
    """value'yu step'in tam katına AŞAĞI yuvarla (Decimal; float modulo adım kaybı yapar)."""
    if step <= 0:
        return float(value)
    v, st = Decimal(str(value)), Decimal(str(step))
    return float((v / st).to_integral_value(rounding=ROUND_DOWN) * st)


def fmt(value: float, step: float) -> str:
    """Adım hassasiyetinde metin (0.01 -> '6.57'; 1 -> '12')."""
    d = Decimal(str(step)).normalize()
    places = max(0, -d.as_tuple().exponent)
    return f"{value:.{places}f}"


def eligible(pos: Any) -> bool:
    """Yedek stop yalnız AÇIK, GERÇEK, uzun, Binance TR kripto pozisyonuna konur (kâğıt/gölge/Alpaca asla)."""
    return (str(getattr(pos, "market", "")).upper() == "CRYPTO"
            and not bool(getattr(pos, "is_paper", False))
            and not str(getattr(pos, "id", "")).startswith("SHADOW")
            and getattr(pos, "status", "") == "OPEN"
            and str(getattr(pos, "side", "BUY")).upper() == "BUY"
            and not bool(getattr(pos, "user_managed", False))      # kullanıcı yönetiminde (borsada kendi emri): bot stop koymaz
            and (bool(getattr(pos, "is_binance_tr", False)) or bool(getattr(pos, "tr_live", False))))


def try_scale(pos: Any, live_try: float) -> Optional[float]:
    """Pozisyon fiyat ölçeği -> TRY çarpanı. TRY kayıtlı pozisyonda 1; USDT ölçekli (tr_live) kayıtta canlı TRY / kayıt fiyatı.
    Güvenilir oran yoksa None (stop KONMAZ: yanlış ölçekte stop anında tetiklenir ya da işe yaramaz)."""
    if str(getattr(pos, "currency", "USD")).upper() == "TRY":
        return 1.0
    cur = float(getattr(pos, "current_price", 0.0) or 0.0)
    if cur <= 0 or live_try <= 0:
        return None
    return live_try / cur


def desired_stop(bot_sl: float, scale: float, live_try: float, tick: float, buffer_pct: float) -> Dict[str, Any]:
    """Borsaya konacak tetik fiyatı (TRY): bot SL x ölçek x (1 - tampon), fiyat adımına AŞAĞI yuvarlı.
    ok=False: stop piyasanın üstünde/çok dibinde (anında tetiklenir ya da borsa reddeder) -> konmaz."""
    if bot_sl <= 0 or scale <= 0 or live_try <= 0:
        return {"ok": False, "why": "SL/fiyat yok"}
    stop = floor_to(float(bot_sl) * float(scale) * (1.0 - float(buffer_pct) / 100.0), tick)
    if stop <= 0:
        return {"ok": False, "why": "stop 0"}
    if stop >= live_try:
        return {"ok": False, "why": f"stop {stop} canlı fiyatın ({live_try}) üstünde: bot SL'si zaten tetiklenmiş olmalı"}
    if stop < live_try * MIN_STOP_RATIO:
        return {"ok": False, "why": f"stop {stop} canlı fiyatın %{int(MIN_STOP_RATIO * 100)}'inin altında (borsa reddeder)"}
    return {"ok": True, "stop": stop}


def plan(*, have_order: bool, cur_stop: float, cur_qty: float, new_stop: float, new_qty: float, tick: float, step: float,
         last_change_ts: float, now: float) -> str:
    """'place' | 'replace' | 'keep'. Yenileme: stop %REPLACE_MIN_PCT ve 1 adımdan fazla değiştiyse ya da miktar 1 lot farklıysa
    (kısmi satış sonrası), soğuma süresi dolduysa."""
    if not have_order:
        return "place"
    moved = abs(new_stop - cur_stop) >= max(tick, cur_stop * REPLACE_MIN_PCT / 100.0) - 1e-12
    qty_changed = abs(new_qty - cur_qty) >= step - 1e-12
    if (moved or qty_changed) and now - float(last_change_ts or 0.0) >= REPLACE_COOLDOWN_S:
        return "replace"
    return "keep"


def _filters(info: Dict[str, Any]) -> Dict[str, float]:
    out = {"tick": 0.0, "step": 0.0, "min_qty": 0.0, "min_notional": 0.0}
    for f in info.get("filters", []) or []:
        ft = f.get("filterType")
        if ft == "PRICE_FILTER":
            out["tick"] = float(f.get("tickSize") or 0.0)
        elif ft == "LOT_SIZE":
            out["step"] = float(f.get("stepSize") or 0.0)
            out["min_qty"] = float(f.get("minQty") or 0.0)
        elif ft in ("NOTIONAL", "MIN_NOTIONAL"):
            out["min_notional"] = float(f.get("minNotional") or 0.0)
    return out


def order_state(client: Any, order_id: Any) -> Dict[str, Any]:
    """Emrin borsadaki durumu: {status, executed_qty, avg_price}. Sorgu hatasında status 'UNKNOWN'."""
    from services.broker.binance_bridge import BinanceTRClient
    try:
        d = client.get_order(order_id)
    except Exception as e:
        return {"status": "UNKNOWN", "error": str(e), "executed_qty": 0.0, "avg_price": 0.0}
    raw = d.get("status", "")
    st = BinanceTRClient.STATUS.get(int(raw), "UNKNOWN") if str(raw).lstrip("-").isdigit() else str(raw).upper() or "UNKNOWN"
    exq = float(d.get("executedQty") or 0.0)
    quote = float(d.get("executedQuoteQty") or 0.0)
    return {"status": st, "executed_qty": exq, "avg_price": (quote / exq) if exq > 0 else 0.0}


def release(client: Any, pos: Any) -> Dict[str, Any]:
    """Bot satmadan ÖNCE yedek emri kaldır. Dönen state:
      'none'      : yedek emir yok
      'cancelled' : iptal edildi (executed_qty>0 ise kısmen dolmuştu)
      'filled'    : borsada ZATEN doldu (pozisyon satılmış; bot tekrar SATMAMALI) — avg_price TRY
      'error'     : iptal/teyit edilemedi (satış yapılmamalı: coinler kilitli olabilir)"""
    oid = getattr(pos, "backup_stop_order_id", None)
    if not oid:
        return {"state": "none"}
    sym = pos.symbol
    st = order_state(client, oid)
    if st["status"] == "FILLED":
        return {"state": "filled", **st}
    if st["status"] in ("CANCELED", "REJECTED", "EXPIRED"):
        _clear(pos)
        return {"state": "cancelled", **st}
    try:
        res = client.cancel_order(sym, oid)
        if isinstance(res, dict) and res.get("code", 0) not in (0, None):
            logger.warning(f"[YEDEK STOP] {sym} iptal yanıtı: {res}")
    except Exception as e:
        logger.warning(f"[YEDEK STOP] {sym} iptal istisnası: {e}")
    st = order_state(client, oid)                            # iptal sırasında dolmuş olabilir: borsadan teyit
    if st["status"] == "FILLED":
        return {"state": "filled", **st}
    if st["status"] in ("CANCELED", "REJECTED", "EXPIRED"):
        held = float(getattr(pos, "backup_stop_qty", 0.0) or 0.0)
        _clear(pos)
        if not wait_unlocked(client, sym, held - float(st.get("executed_qty") or 0.0)):
            # emir iptal oldu ama bakiye hâlâ kilitli görünüyor: satış şimdi yapılırsa 'lot altında' diye atlanırdı -> çağıran yeniden dener
            logger.warning(f"[YEDEK STOP] {sym} emri {oid} iptal edildi ama bakiye henüz serbest değil: satış bir sonraki turda.")
            return {"state": "error", "why": "bakiye henüz serbest değil", **st}
        logger.info(f"🛡️ [YEDEK STOP] {sym} borsa emri {oid} iptal edildi (bot kendi çıkışını yapıyor).")
        return {"state": "cancelled", **st}
    return {"state": "error", **st}


def wait_unlocked(client: Any, sym: str, need_qty: float, timeout_s: float = 4.0, step_s: float = 0.5,
                  sleep=time.sleep) -> bool:
    """İptal sonrası borsa bakiyesinin serbest kalmasını bekle (Binance TR'de kilit birkaç saniye gecikebiliyor)."""
    if need_qty <= 0:
        return True
    asset = sym.split("_")[0]
    waited = 0.0
    while True:
        try:
            bal = client.get_asset_balance(asset) or {}
            if float(bal.get("free") or 0.0) >= need_qty * 0.999:
                return True
        except Exception:
            pass
        if waited >= timeout_s:
            return False
        sleep(step_s)
        waited += step_s


def _clear(pos: Any) -> None:
    pos.backup_stop_order_id = None
    pos.backup_stop_price = 0.0
    pos.backup_stop_qty = 0.0


def sync_one(client: Any, pos: Any, buffer_pct: float, now: Optional[float] = None) -> Dict[str, Any]:
    """Tek pozisyon için yedek emri kur/taşı/doğrula. Dönen action: placed | replaced | kept | filled | skipped | error.
    'filled' dönerse çağıran pozisyonu CLOSED_SL_BORSA ile (borsaya satış göndermeden) kapatmalıdır."""
    now = time.time() if now is None else now
    sym = pos.symbol
    oid = getattr(pos, "backup_stop_order_id", None)
    if oid:
        st = order_state(client, oid)
        if st["status"] == "FILLED":
            return {"action": "filled", **st}
        if st["status"] in ("CANCELED", "REJECTED", "EXPIRED"):
            logger.warning(f"[YEDEK STOP] {sym} emri {oid} borsada {st['status']} (bot dışında kaldırılmış): yeniden kurulacak.")
            _clear(pos)
            oid = None
        elif st["status"] == "UNKNOWN":
            return {"action": "error", "why": f"emir durumu okunamadı: {st.get('error')}"}
    info = client.get_symbol_info(sym) or {}
    fl = _filters(info)
    if fl["tick"] <= 0 or fl["step"] <= 0:
        return {"action": "skipped", "why": "sembol filtresi yok"}
    live = float((client.get_symbol_ticker(sym) or {}).get("price", 0) or 0)
    scale = try_scale(pos, live)
    if scale is None:
        return {"action": "skipped", "why": "TRY ölçeği yok"}
    want = desired_stop(float(pos.stop_loss_price), scale, live, fl["tick"], buffer_pct)
    if not want["ok"]:
        return {"action": "skipped", "why": want["why"]}
    bal = client.get_asset_balance(sym.split("_")[0]) or {}
    free, locked = float(bal.get("free") or 0.0), float(bal.get("locked") or 0.0)
    ours = float(getattr(pos, "backup_stop_qty", 0.0) or 0.0) if oid else 0.0
    qty = floor_to(min(float(pos.quantity), free + ours), fl["step"])     # yalnız botun miktarı; kullanıcının kilitli emirleri sayılmaz
    if qty < fl["min_qty"] or qty <= 0 or qty * want["stop"] < fl["min_notional"]:
        return {"action": "skipped", "why": f"miktar yetersiz ({qty}; serbest {free}, kilitli {locked})"}
    act = plan(have_order=bool(oid), cur_stop=float(getattr(pos, "backup_stop_price", 0.0) or 0.0),
               cur_qty=float(getattr(pos, "backup_stop_qty", 0.0) or 0.0), new_stop=want["stop"], new_qty=qty,
               tick=fl["tick"], step=fl["step"], last_change_ts=float(getattr(pos, "backup_stop_ts", 0.0) or 0.0), now=now)
    if act == "keep":
        return {"action": "kept", "stop": pos.backup_stop_price, "qty": pos.backup_stop_qty}
    if act == "replace":
        rel = release(client, pos)
        if rel["state"] == "filled":
            return {"action": "filled", **rel}
        if rel["state"] == "error":
            return {"action": "error", "why": "eski emir iptal edilemedi"}
        if rel.get("executed_qty", 0.0) > 0:            # iptalden önce kısmen dolmuş: kalan miktar kadar yeniden kur
            pos.quantity = round(max(0.0, float(pos.quantity) - rel["executed_qty"]), 8)
            pos.backup_stop_partial_qty = float(getattr(pos, "backup_stop_partial_qty", 0.0) or 0.0) + rel["executed_qty"]
            logger.error(f"🚨 [YEDEK STOP] {sym} iptalden önce {rel['executed_qty']} adet borsada satılmış; kalan {pos.quantity}.")
            qty = floor_to(min(float(pos.quantity), qty), fl["step"])
            if qty < fl["min_qty"] or qty <= 0:
                return {"action": "skipped", "why": "kalan miktar lot altında"}
    try:
        od = client.create_order(symbol=sym, side="SELL", type="STOP_LOSS", quantity=fmt(qty, fl["step"]),
                                 stopPrice=fmt(want["stop"], fl["tick"]))
    except Exception as e:
        pos.backup_stop_error = str(e)[:200]
        logger.error(f"🚨 [YEDEK STOP] {sym} borsa stop emri KONAMADI: {e}")
        return {"action": "error", "why": str(e)[:200]}
    pos.backup_stop_order_id = od.get("orderId")
    pos.backup_stop_price = want["stop"]
    pos.backup_stop_qty = qty
    pos.backup_stop_scale = scale
    pos.backup_stop_ts = now
    pos.backup_stop_error = None
    verb = "TAŞINDI" if act == "replace" else "KONDU"
    logger.info(f"🛡️ [YEDEK STOP] {sym} borsa stop emri {verb}: {fmt(qty, fl['step'])} adet, tetik {fmt(want['stop'], fl['tick'])} TRY "
                f"(bot SL {pos.stop_loss_price} -%{buffer_pct}, canlı {live}) id={pos.backup_stop_order_id}")
    return {"action": "replaced" if act == "replace" else "placed", "stop": want["stop"], "qty": qty}
