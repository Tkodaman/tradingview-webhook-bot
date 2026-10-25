"""AKIŞ KAYDEDİCİ (yalnız kayıt — hiçbir karara bağlı DEĞİL). Ar-Ge 25 Eki dış tarama sonucu iki yeni bilgi kaynağı:

1) Tasfiyeler: Binance USD-M `!forceOrder@arr`. Borsa çift başına saniyede EN FAZLA 1 olay yollar -> veri bir ÖRNEKLEMDİR, toplam değil.
   Literatür (arXiv 2607.27070): fiyat kademeli çöküşten önce uyarı vermiyor, öncü ipuçları ileri testte tutmuyor -> ancak defans
   bağlamı adayıdır; walk-forward kanıtı olmadan puana/kapıya bağlanmaz.
2) Çeyrek saat açılış dengesizliği (REST /fapi/v1/aggTrades, çeyrek başına 6 çağrı) (arXiv 2607.09426, Binance vadelileri 2021-24): her :00/:15/:30/:45'in ilk 10 sn'sindeki
   (taker alış - taker satış)/toplam hacim 4-12 sa getiriyi öngörüyor; etki ~5-17 bp (tur maliyetimizin altında) -> yalnız
   zamanlama filtresi adayı.

Bellek: yalnız İÇİNDEKİ çeyrek saatin özeti tutulur (sembol sayısı sınırlı); her çeyrek saat kapanınca diske tek satır yazılır, sıfırlanır.
Çıktı: data/flow_quarters.jsonl  {"t": çeyrek başı (sn), "liq": {SYM: [uzun_tasfiye_usd, kısa_tasfiye_usd, adet]}, "open": {SYM: [dengesizlik, hacim_usd, adet]}}
Kapatmak: FLOW_RECORDER=0.
"""
import json
import os
import time
from typing import Dict, List, Optional

from core.logger import logger

# 25 Eki ölçümü: eski /stream yolu bağlantıyı kabul edip HİÇ veri göndermiyor; piyasa akışları yalnız /market/ yolundan geliyor.
WS_BASE = "wss://fstream.binance.com/market/stream?streams="
SILENCE_S = 600.0              # bu kadar süre mesaj yoksa bağlantı sessiz sayılır, yeniden kurulur
REST_AGG = "https://fapi.binance.com/fapi/v1/aggTrades"
OPEN_SYMBOLS = ["btcusdt", "ethusdt", "xrpusdt", "solusdt", "dogeusdt", "adausdt"]  # makaledeki altı kontrat
OPEN_WINDOW_S = 10.0
QUARTER_S = 900
MAX_LIQ_SYMBOLS = 400          # bellek tavanı: bir çeyrekte en fazla bu kadar farklı sembol
OUT_PATH = os.path.join("data", "flow_quarters.jsonl")
MAX_FILE_BYTES = 200 * 1024 * 1024


def quarter_start(ts: float) -> int:
    return int(ts // QUARTER_S) * QUARTER_S


def in_open_window(ts: float) -> bool:
    return (ts - quarter_start(ts)) < OPEN_WINDOW_S


class QuarterAggregator:
    """SAF: olayları çeyrek saat kovasında toplar; kova değişince kapanan kovanın satırını döndürür."""

    def __init__(self):
        self.t: Optional[int] = None
        self.liq: Dict[str, List[float]] = {}
        self.open: Dict[str, List[float]] = {}   # SYM -> [alış_usd, satış_usd, adet]

    def _roll(self, ts: float) -> Optional[dict]:
        q = quarter_start(ts)
        if self.t is None:
            self.t = q
            return None
        if q == self.t:
            return None
        row = self.row()
        self.t, self.liq, self.open = q, {}, {}
        return row

    def row(self) -> dict:
        op = {}
        for s, (b, a, n) in self.open.items():
            tot = b + a
            if tot > 0:
                op[s] = [round((b - a) / tot, 4), round(tot, 2), int(n)]
        return {"t": self.t, "liq": {s: [round(v[0], 2), round(v[1], 2), int(v[2])] for s, v in self.liq.items()}, "open": op}

    def add_liquidation(self, ts: float, symbol: str, side: str, usd: float) -> Optional[dict]:
        """side: emir yönü. SELL = UZUN pozisyon tasfiye edildi, BUY = KISA pozisyon tasfiye edildi."""
        out = self._roll(ts)
        v = self.liq.get(symbol)
        if v is None:
            if len(self.liq) >= MAX_LIQ_SYMBOLS:
                return out
            v = self.liq[symbol] = [0.0, 0.0, 0]
        v[0 if side == "SELL" else 1] += usd
        v[2] += 1
        return out

    def add_trade(self, ts: float, symbol: str, usd: float, buyer_is_maker: bool) -> Optional[dict]:
        """Yalnız çeyrek başının ilk OPEN_WINDOW_S saniyesi sayılır. buyer_is_maker=True -> satıcı agresif (taker satış)."""
        out = self._roll(ts)
        if in_open_window(ts):
            v = self.open.setdefault(symbol, [0.0, 0.0, 0])
            v[1 if buyer_is_maker else 0] += usd
            v[2] += 1
        return out


def parse(msg: dict):
    """Birleşik akış mesajı -> ('liq', ts, sym, side, usd) | ('trade', ts, sym, usd, m) | None."""
    data = msg.get("data") or {}
    ev = data.get("e")
    if ev == "forceOrder":
        o = data.get("o") or {}
        qty = float(o.get("z") or o.get("q") or 0.0)
        px = float(o.get("ap") or o.get("p") or 0.0)
        return ("liq", float(o.get("T") or data.get("E")) / 1000.0, str(o.get("s", "")).upper(), str(o.get("S", "")), qty * px)
    if ev == "aggTrade":
        return ("trade", float(data["T"]) / 1000.0, str(data["s"]).upper(), float(data["p"]) * float(data["q"]), bool(data["m"]))
    return None


class FlowRecorder:
    def __init__(self, path: str = OUT_PATH):
        self.path = path
        self.agg = QuarterAggregator()
        self.rows_written = 0
        self.last_msg_ts = 0.0

    def handle(self, msg: dict) -> None:
        p = parse(msg)
        if p is None:
            return
        self.last_msg_ts = time.time()
        if p[0] == "liq":
            row = self.agg.add_liquidation(p[1], p[2], p[3], p[4])
        else:
            row = self.agg.add_trade(p[1], p[2], p[3], p[4])
        if row is not None:
            self.write(row)

    def write(self, row: dict) -> None:
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            if os.path.exists(self.path) and os.path.getsize(self.path) > MAX_FILE_BYTES:
                return
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, separators=(",", ":")) + "\n")
            self.rows_written += 1
        except Exception as e:
            logger.error(f"[AKIŞ KAYDI] yazma hatası: {e}")

    def status(self) -> dict:
        return {"rows_written": self.rows_written, "last_msg_age_s": round(time.time() - self.last_msg_ts, 1) if self.last_msg_ts else None,
                "current_quarter": self.agg.t, "liq_symbols": len(self.agg.liq), "path": self.path}

    def fetch_open(self, q: int, http_get=None) -> int:
        """Çeyrek başının ilk OPEN_WINDOW_S saniyesindeki işlemleri REST'ten alır (sürekli işlem akışı dinlemek yerine:
        çeyrek başına sembol sayısı kadar çağrı). Sayfalama fromId ile; en fazla 5 sayfa. Dönen: eklenen işlem sayısı."""
        import requests
        http_get = http_get or (lambda url, params: requests.get(url, params=params, timeout=10).json())
        start_ms, end_ms, added = q * 1000, int((q + OPEN_WINDOW_S) * 1000) - 1, 0
        for sym in OPEN_SYMBOLS:
            params = {"symbol": sym.upper(), "startTime": start_ms, "endTime": end_ms, "limit": 1000}
            for _ in range(5):
                try:
                    part = http_get(REST_AGG, params)
                except Exception as e:
                    logger.warning(f"[AKIŞ KAYDI] {sym} açılış işlemleri alınamadı: {e}")
                    break
                if not isinstance(part, list) or not part:
                    break
                for t in part:
                    ts = float(t["T"]) / 1000.0
                    if ts * 1000 > end_ms:
                        continue
                    row = self.agg.add_trade(ts, sym.upper(), float(t["p"]) * float(t["q"]), bool(t["m"]))
                    if row is not None:
                        self.write(row)
                    added += 1
                if len(part) < 1000:
                    break
                params = {"symbol": sym.upper(), "fromId": int(part[-1]["a"]) + 1, "limit": 1000}
        return added

    async def open_loop(self) -> None:
        """Her çeyrek başından 20 sn sonra açılış penceresini çek; çeyrek değişimini tasfiye akışı sessizken de tetikle."""
        import asyncio
        while True:
            now = time.time()
            q = quarter_start(now)
            target = q + OPEN_WINDOW_S + 10.0
            if now >= target:
                target += QUARTER_S
                q += QUARTER_S
            await asyncio.sleep(target - now)
            try:
                row = self.agg._roll(q)      # önceki çeyreği kapat (tasfiye olmasa da satır yazılsın)
                if row is not None:
                    self.write(row)
                await asyncio.to_thread(self.fetch_open, q)
            except Exception as e:
                logger.error(f"[AKIŞ KAYDI] açılış döngüsü hatası: {e}")

    async def run_loop(self) -> None:
        import asyncio
        import websockets
        asyncio.create_task(self.open_loop())
        url = WS_BASE + "!forceOrder@arr"
        backoff = 5.0
        logger.info("🌊 [AKIŞ KAYDI] tasfiye akışı + çeyrek saat açılış dengesizliği kaydı başladı (yalnız kayıt).")
        while True:
            try:
                async with websockets.connect(url, open_timeout=60, ping_interval=20, ping_timeout=20, max_size=2 ** 20) as ws:
                    backoff = 5.0
                    while True:
                        try:
                            raw = await asyncio.wait_for(ws.recv(), SILENCE_S)
                        except asyncio.TimeoutError:
                            raise RuntimeError(f"{SILENCE_S:.0f} sn hiç tasfiye mesajı yok (sessiz bağlantı; yol/akış değişmiş olabilir)")
                        try:
                            self.handle(json.loads(raw))
                        except Exception:
                            continue
            except Exception as e:
                logger.warning(f"[AKIŞ KAYDI] bağlantı koptu ({e}); {backoff:.0f} sn sonra yeniden.")
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 300.0)


flow_recorder = FlowRecorder()
