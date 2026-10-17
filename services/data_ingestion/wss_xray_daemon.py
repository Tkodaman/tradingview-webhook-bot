import asyncio
import json
import time
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import urllib.request   # noqa: F401  (ortak modüller İŞ PARÇACIKLARI başlamadan yüklenir: evren eşitleme iş parçacığı `urllib.request`,
import requests          # noqa: F401  geçmiş doldurma işçileri `requests` içe aktarırken http.client/email modül kilidinde KİLİTLENİYORDU;
import websockets        #            daemon 15 Eki 13:25'ten beri veri yazmıyordu, X-Ray iki gün boyunca yoktu)
from collections import defaultdict
from core.logger import logger
from services.data_ingestion.asset_universe_manager import asset_universe_manager

CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wss_xray_cache.json")

# Bellek içi toplayıcı: Taker Buy ve Total Volume
# sym -> {"taker_buy": float, "total": float, "last_update": timestamp, "kline_history": list, "current_kline_t": int}
xray_data = defaultdict(lambda: {"taker_buy": 0.0, "total": 0.0, "last_update": 0, "kline_history": [], "current_kline_t": 0})

REST_BASE = "https://data-api.binance.vision/api/v3"

# İLERLEME BEKÇİSİ (dovudo/tradingview-websocket sağlık izleyicisinden uyarlandı): süreç "online" görünüp hiçbir şey yapmıyorsa
# (17 Eki: modül içe aktarma kilitlenmesi, iki gün sessiz) pm2'nin göremediği takılmayı bu bekçi görür ve süreci sonlandırır; pm2 yeniden başlatır.
# İş parçacığı tabanlıdır: olay döngüsü kilitlense de çalışır.
STALL_LIMIT_S = 300.0
_last_progress = time.time()


def _touch() -> None:
    global _last_progress
    _last_progress = time.time()


def stalled(last_progress: float, now: float, limit: float = STALL_LIMIT_S) -> bool:
    """SAF: son ilerlemeden bu yana `limit` saniyeden fazla geçtiyse takılmıştır."""
    return (now - last_progress) > limit


def _watchdog_thread() -> None:
    while True:
        time.sleep(30.0)
        if stalled(_last_progress, time.time()):
            logger.error(f"[WSS DAEMON] {STALL_LIMIT_S:.0f} sn'dir ilerleme yok (takılma): süreç sonlandırılıyor, pm2 yeniden başlatacak.")
            os._exit(3)


def _backfill_one(sym_upper: str) -> bool:
    """Son 2 KAPANMIŞ 15 dk mumun taker alış/toplam hacmini REST'ten alır. Yeniden başlatmada X-Ray penceresi 30 dk geriden başlar
    (eskiden 5+ dk boyunca tüm semboller XR=None idi: deploy her seferinde 'alım akışı' kanıtını siliyordu)."""
    import requests
    r = requests.get(f"{REST_BASE}/klines", params={"symbol": sym_upper, "interval": "15m", "limit": 4}, timeout=10)
    r.raise_for_status()
    now_ms = time.time() * 1000.0
    closed = [k for k in r.json() if float(k[6]) < now_ms][-2:]
    if not closed:
        return False
    xray_data[sym_upper]["kline_history"] = [{"taker_buy": float(k[10]), "total": float(k[7]), "t": int(k[0])} for k in closed]
    return True


def _backfill_missing(symbols_upper):
    from concurrent.futures import ThreadPoolExecutor
    todo = [s for s in symbols_upper if not xray_data[s]["kline_history"]]
    if not todo:
        return 0
    def safe(sv):
        try:
            return _backfill_one(sv)
        except Exception:
            return False
    with ThreadPoolExecutor(max_workers=6) as ex:
        ok = sum(1 for v in ex.map(safe, todo) if v)
    logger.info(f"[WSS DAEMON] X-Ray geçmiş doldurma: {ok}/{len(todo)} sembol (restart sonrası ısınma beklenmez).")
    return ok


async def binance_xray_stream():
    """
    Tüm kripto assetleri için Binance aggTrade (veya kline) stream'ine bağlanır.
    İfşa olmadan (REST limitlerine takılmadan) X-Ray verisini dinler.
    Biz kline (15m) dinleyeceğiz, çünkü taker buy / total volume kline'da var.
    """
    logger.info("[WSS DAEMON] Binance X-Ray WebSocket kalkanı başlatılıyor...")
    
    while True:
        try:
            _touch()
            # Dinamik Binance Evrenini Senkronize Et
            asset_universe_manager._refresh_dynamic_binance_universe()
            raw_universe = getattr(asset_universe_manager, "master_crypto_universe", [])
            # [R7] Eskiden sorted(...)[:100] ALFABETİK ilk 100'ü alıyordu: 'N'den sonraki (SOL, SUI, XRP...) varlıklara
            # hiç X-Ray gelmiyor, istemci onlara sahte nötr 1.0 yazıyordu. Evren sırası korunur, sınır 200.
            crypto_symbols = list(dict.fromkeys([
                sym.replace("BINANCE:", "").replace("CRYPTO:", "").lower()
                for sym in raw_universe
                if "USDT" in sym and not asset_universe_manager._is_meme_or_junk(sym)
            ]))[:200]
            
            if not crypto_symbols:
                logger.warning("[WSS DAEMON] İzlenecek kripto asset bulunamadı.")
                await asyncio.sleep(5)
                continue

            try:
                await asyncio.to_thread(_backfill_missing, [c.upper() for c in crypto_symbols])
            except Exception as _e_bf:
                logger.warning(f"[WSS DAEMON] geçmiş doldurma atlandı: {_e_bf}")

            # Binance Kline 15m dinleyelim: <symbol>@kline_15m
            streams = [f"{sym}@kline_15m" for sym in crypto_symbols]
            stream_url = f"wss://stream.binance.com:9443/stream?streams={'/'.join(streams)}"

            async with websockets.connect(stream_url) as websocket:
                logger.info(f"[WSS DAEMON] {len(crypto_symbols)} temizlenmiş kurumsal altyapı varlığı için hafifletilmiş WSS tüneli kuruldu (100 Varlık Sınırı).")
                connect_time = time.time()
                last_dump_time = time.time()
                while True:
                    # Her 15 dakikada bir yeni çıkan roketleri yakalamak için tüneli yenile
                    if time.time() - connect_time > 900:
                        logger.info("[WSS DAEMON] Yeni roketler için dinamik WSS tüneli güncelleniyor...")
                        break

                    # Kline akışı saniyeler içinde gelir; 90 sn sessizlik = ölü bağlantı -> TimeoutError -> dıştaki except yeniden bağlanır
                    response = await asyncio.wait_for(websocket.recv(), timeout=90.0)
                    _touch()
                    data = json.loads(response)
                    
                    if "data" in data and "k" in data["data"]:
                        k = data["data"]["k"]
                        sym = data["data"]["s"].upper()
                        
                        total_vol = float(k["q"])  # Quote Asset Volume (Total USDT)
                        taker_buy_vol = float(k["Q"])  # Taker Buy Quote Asset Volume (Taker USDT)
                        kline_start_time = int(k["t"]) # Candle start time in ms
                        
                        # 45D Kümülatif (Rolling Window) Geçmiş Mum Kontrolü
                        if xray_data[sym]["current_kline_t"] == 0:
                            xray_data[sym]["current_kline_t"] = kline_start_time
                            
                        # Eğer mum değiştiyse (Yeni 15 Dk başladıysa), kapanan mumu geçmiş havuzuna at
                        if kline_start_time != xray_data[sym]["current_kline_t"]:
                            old_taker_buy = xray_data[sym].get("taker_buy", 0.0)
                            old_total = xray_data[sym].get("total", 0.0)
                            xray_data[sym]["kline_history"].append({"taker_buy": old_taker_buy, "total": old_total,
                                                                    "t": xray_data[sym]["current_kline_t"]})
                            
                            # Sadece son 2 kapanmış mumu (30 Dk) havuzda tut. +1 Mevcut = 45D Kümülatif
                            if len(xray_data[sym]["kline_history"]) > 2:
                                xray_data[sym]["kline_history"].pop(0)
                                
                            xray_data[sym]["current_kline_t"] = kline_start_time
                        
                        xray_data[sym]["taker_buy"] = taker_buy_vol
                        xray_data[sym]["total"] = total_vol
                        xray_data[sym]["last_update"] = time.time()
                        
                        # Minimum 5 saniyede bir JSON dosyasına dumpla (Disk I/O ve döngü rahatlatıldı)
                        now_t = time.time()
                        if now_t - last_dump_time >= 5.0:
                            last_dump_time = now_t
                            _dump_to_cache()
                            
        except Exception as e:
            logger.error(f"[WSS DAEMON] Bağlantı koptu veya hata: {e}. 5sn sonra yeniden denenecek...")
            await asyncio.sleep(5)

def _dump_to_cache():
    # Cache dosyasına yaz, böylece tradingview_live_client.py buradan okuyabilsin.
    output = {}
    now = time.time()
    now_ms = now * 1000.0
    for sym, stats in xray_data.items():
        if now - stats["last_update"] < 300: # Son 5 dk içinde güncellenmiş (istemci ayrıca 120 sn tazelik ister)
            cur_t = stats.get("current_kline_t", 0)
            if cur_t <= 0 or now_ms - cur_t > 20 * 60 * 1000:
                continue                      # canlı mum bayat: pencere güvenilmez
            # Yalnız CANLI mumdan hemen önceki, BİTİŞİK 2 mum havuza girer (kopukluk/yeniden bağlanma sonrası eski mumlar
            # yeni mumla 'bitişikmiş' gibi toplanıyordu).
            valid = [h for h in stats["kline_history"] if cur_t - 2 * 900_000 <= h.get("t", 0) < cur_t]
            # Pencere SABİT 45 dk DEĞİLDİR: 15 dk * bitişik mum + canlı mumun geçen süresi (30-45 dk; yeniden başlatmada daha az)
            live_min = max(0.0, min(15.0, (now_ms - cur_t) / 60000.0))
            window_min = 15.0 * len(valid) + live_min
            if window_min < 5.0:
                continue                      # çok az veri: oran güvenilmez, UYDURULMAZ (istemci None görür)
            # Gerçek Kümülatif Toplam (bitişik geçmiş mumlar + canlı mum)
            hist_taker_buy = sum([h["taker_buy"] for h in valid])
            hist_total = sum([h["total"] for h in valid])
            
            final_taker_buy = hist_taker_buy + stats["taker_buy"]
            final_total = hist_total + stats["total"]
            final_taker_sell = final_total - final_taker_buy
            
            if final_total <= 0:
                continue                      # toplam hacim yok: oran hesaplanamaz, UYDURULMAZ
            capped = False
            if final_taker_sell > 0:
                raw_ratio = round(final_taker_buy / final_taker_sell, 2)
                if raw_ratio > 9.99:
                    raw_ratio, capped = 9.99, True
            else:                             # gerçekten hiç satış yok (tek taraflı alım): üst sınır, işaretli
                raw_ratio, capped = 9.99, True
                
            # Kaos Önleyici EMA (Hala koruma olarak kalabilir, ama asıl işi Rolling Window yapıyor)
            old_ratio = stats.get("smoothed_ratio", raw_ratio)
            smoothed_ratio = round((old_ratio * 0.90) + (raw_ratio * 0.10), 2)
            stats["smoothed_ratio"] = smoothed_ratio
            
            output[sym] = {
                "xray_ratio": smoothed_ratio,
                "xray_raw": raw_ratio,
                "capped": capped,
                "window_min": int(round(window_min)),
                "xray_imbalance": round((final_taker_buy - final_taker_sell) / final_total, 4),   # (alış-satış)/toplam, -1..+1 simetrik
                "taker_buy": final_taker_buy,
                "taker_sell": final_taker_sell,
                "ts": stats["last_update"]
            }
            
    tmp = CACHE_FILE + ".tmp"             # atomik yazım: istemci yarım dosya okumasın
    with open(tmp, "w") as f:
        json.dump(output, f)
    os.replace(tmp, CACHE_FILE)

if __name__ == "__main__":
    import threading
    threading.Thread(target=_watchdog_thread, daemon=True, name="WssWatchdog").start()
    try:
        asyncio.run(binance_xray_stream())
    except KeyboardInterrupt:
        logger.info("[WSS DAEMON] Kapatılıyor...")
