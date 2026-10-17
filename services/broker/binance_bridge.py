from typing import Dict, Any, List
import time
import math
from decimal import Decimal, ROUND_DOWN


def append_fill_log(symbol: str, side: str, fill: dict, path: str = None) -> None:
    """GÖZLEM: gerçek Binance TR dolumunun ham borsa yanıtını (komisyon/ücret alanları dahil) bir dosyaya ekler. Emir davranışını
    etkilemez, hata verirse yutulur. Amaç: gidiş-dönüş maliyeti VARSAYIM (bugün %0.15/bacak) yerine ölçülsün; limit (maker) emir kararı buna bağlı."""
    try:
        import json as _json, os as _os, time as _time
        path = path or _os.path.join(_os.getcwd(), "data", "tr_fill_log.jsonl")
        row = {"ts": round(_time.time(), 1), "symbol": symbol, "side": side, "status": fill.get("status"),
               "executed_qty": fill.get("executed_qty"), "executed_quote": fill.get("executed_quote"),
               "liquidity": fill.get("liquidity", "taker"), "raw": fill.get("raw")}
        with open(path, "a", encoding="utf-8") as f:
            f.write(_json.dumps(row, ensure_ascii=False, default=str) + "\n")
    except Exception:
        pass


def _floor_step(qty: float, step: float, precision: int) -> float:
    """qty'yi step'in tam katına AŞAĞI yuvarla (Decimal: float modulo 0.0025 -> 0.00249 gibi adım kaybı yapıyordu)."""
    try:
        q, st = Decimal(str(qty)), Decimal(str(step))
        return float((q / st).to_integral_value(rounding=ROUND_DOWN) * st)
    except Exception:
        return round(qty - (qty % step), precision)
from core.logger import logger
from core.config import settings
from services.broker.base import BaseBroker

import requests
import hmac
import hashlib
from urllib.parse import urlencode

try:
    from binance.client import Client
    from binance.exceptions import BinanceAPIException
except ImportError:
    Client = None
    BinanceAPIException = Exception


class BinanceTRClient:
    """
    Binance TR (https://www.binance.tr) REST API İstemcisi.
    HMAC-SHA256 imzalı uç noktalar ile alım-satım, bakiye ve tahta derinliği yönetir.
    """
    SIDE_BUY = "BUY"
    SIDE_SELL = "SELL"
    ORDER_TYPE_MARKET = "MARKET"
    ORDER_TYPE_LIMIT = "LIMIT"
    ORDER_TYPE_STOP_LOSS_LIMIT = "STOP_LOSS_LIMIT"
    ORDER_TYPE_TAKE_PROFIT_LIMIT = "TAKE_PROFIT_LIMIT"

    def __init__(self, api_key: str, secret_key: str, base_url: str = "https://www.binance.tr"):
        self.api_key = api_key
        self.secret_key = secret_key
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({
            "X-MBX-APIKEY": self.api_key,
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) TradingBot/2.0"
        })
        self._symbols_cache = {}
        self._symbols_cache_time = 0.0

    def _sign_and_request(self, method: str, path: str, params: dict = None) -> dict:
        if params is None:
            params = {}
        params["timestamp"] = int(time.time() * 1000)
        query_str = urlencode(sorted([(k, str(v)) for k, v in params.items()]))
        sig = hmac.new(self.secret_key.encode("utf-8"), query_str.encode("utf-8"), hashlib.sha256).hexdigest()
        url = f"{self.base_url}{path}?{query_str}&signature={sig}"
        try:
            if method.upper() == "GET":
                resp = self.session.get(url, timeout=10)
            else:
                resp = self.session.post(url, timeout=10)
            
            data = resp.json()
            if resp.status_code != 200 or data.get("code", 0) != 0:
                logger.error(f"[BINANCE TR API ERROR] {path} HTTP {resp.status_code}: {data}")
            return data
        except Exception as e:
            logger.error(f"[BINANCE TR API REQ EXCEPTION] {path}: {e}")
            return {"code": -1, "msg": str(e), "data": {}}

    def get_account(self) -> dict:
        data = self._sign_and_request("GET", "/open/v1/account/spot")
        balances = data.get("data", {}).get("accountAssets", []) or data.get("data", {}).get("balances", [])
        return {"balances": balances}

    def get_asset_balance(self, asset: str) -> dict:
        acc = self.get_account()
        for b in acc.get("balances", []):
            if b.get("asset", "").upper() == asset.upper():
                return b
        return {"asset": asset, "free": "0", "locked": "0"}

    def get_symbol_info(self, symbol: str) -> dict:
        now = time.time()
        if not self._symbols_cache or (now - self._symbols_cache_time > 600):
            try:
                r = requests.get(f"{self.base_url}/open/v1/common/symbols", headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
                if r.status_code == 200:
                    d = r.json()
                    for item in d.get("data", {}).get("list", []):
                        sym_name = item.get("symbol", "").upper()
                        self._symbols_cache[sym_name] = item
                        self._symbols_cache[sym_name.replace("_", "")] = item
                    self._symbols_cache_time = now
            except Exception as e:
                logger.error(f"[BINANCE TR SYMBOLS CACHE] {e}")

        clean = symbol.upper()
        if clean in self._symbols_cache:
            return self._symbols_cache[clean]
        clean_no_score = clean.replace("_", "")
        if clean_no_score in self._symbols_cache:
            return self._symbols_cache[clean_no_score]
        return {}

    def get_symbol_ticker(self, symbol: str) -> dict:
        clean_sym = symbol.upper()
        if "_" not in clean_sym:
            if clean_sym.endswith("TRY"):
                clean_sym = clean_sym[:-3] + "_TRY"
            elif clean_sym.endswith("USDT"):
                clean_sym = clean_sym[:-4] + "_USDT"
            else:
                clean_sym = clean_sym + "_TRY"
        try:
            r = requests.get(f"{self.base_url}/open/v1/market/depth?symbol={clean_sym}&limit=5", headers={"User-Agent": "Mozilla/5.0"}, timeout=5)
            if r.status_code == 200:
                d = r.json()
                bids = d.get("data", {}).get("bids", [])
                asks = d.get("data", {}).get("asks", [])
                if bids and asks:
                    best_bid = float(bids[0][0])
                    best_ask = float(asks[0][0])
                    mid_price = (best_bid + best_ask) / 2.0
                    return {"symbol": clean_sym, "price": str(mid_price)}
                elif bids:
                    return {"symbol": clean_sym, "price": str(bids[0][0])}
        except Exception as e:
            logger.error(f"[BINANCE TR TICKER ERROR] {clean_sym}: {e}")
        return {"symbol": clean_sym, "price": "0.0"}

    def get_book(self, symbol: str) -> tuple:
        """(en iyi alış, en iyi satış) — maker giriş fiyatı için. Ölçülemezse istisna (çağıran piyasa emrine düşer)."""
        clean_sym = self._tr_symbol(symbol)
        r = requests.get(f"{self.base_url}/open/v1/market/depth?symbol={clean_sym}&limit=5", headers={"User-Agent": "Mozilla/5.0"}, timeout=5)
        d = (r.json() or {}).get("data") or {}
        return float(d["bids"][0][0]), float(d["asks"][0][0])

    def get_all_tickers(self) -> list:
        try:
            r = requests.get(f"{self.base_url}/open/v1/market/ticker/price", headers={"User-Agent": "Mozilla/5.0"}, timeout=5)
            if r.status_code == 200:
                d = r.json()
                return d.get("data", {}).get("list", [])
        except Exception:
            pass
        return []

    def get_order(self, order_id) -> dict:
        """Tek emrin borsadaki gerçek durumu (GET /open/v1/orders/detail): status, executedQty, executedQuoteQty."""
        data = self._sign_and_request("GET", "/open/v1/orders/detail", {"orderId": order_id})
        if not isinstance(data, dict) or data.get("code", 0) != 0:
            raise RuntimeError(f"Binance TR emir sorgusu başarısız: {data}")
        return data.get("data") or {}

    def get_open_orders(self, symbol: str) -> list:
        clean_sym = symbol.upper()
        if "_" not in clean_sym:
            if clean_sym.endswith("TRY"): clean_sym = clean_sym[:-3] + "_TRY"
            elif clean_sym.endswith("USDT"): clean_sym = clean_sym[:-4] + "_USDT"
            else: clean_sym = clean_sym + "_TRY"
        data = self._sign_and_request("GET", "/open/v1/orders", {"symbol": clean_sym})
        return data.get("data", {}).get("list", [])

    def cancel_order(self, symbol: str, orderId: int) -> dict:
        clean_sym = symbol.upper()
        if "_" not in clean_sym:
            if clean_sym.endswith("TRY"): clean_sym = clean_sym[:-3] + "_TRY"
            elif clean_sym.endswith("USDT"): clean_sym = clean_sym[:-4] + "_USDT"
            else: clean_sym = clean_sym + "_TRY"
        return self._sign_and_request("POST", "/open/v1/orders/cancel", {"symbol": clean_sym, "orderId": orderId})

    # Binance TR open API (https://www.binance.tr/apidocs/ POST /open/v1/orders): side ve type SAYISAL.
    # Eskiden "SELL"/"MARKET" metni gönderiliyordu -> 'Incorrect Order Type' (3201): bot hiçbir emri borsada gerçekleştiremiyordu.
    SIDE_CODE = {"BUY": 0, "SELL": 1}
    TYPE_CODE = {"LIMIT": 1, "MARKET": 2, "STOP_LOSS": 3, "STOP_LOSS_LIMIT": 4, "TAKE_PROFIT": 5, "TAKE_PROFIT_LIMIT": 6, "LIMIT_MAKER": 7}
    TIF_CODE = {"GTC": 1, "IOC": 2, "FOK": 3, "GTX": 4}
    STATUS = {-2: "SYSTEM_PROCESSING", 0: "NEW", 1: "PARTIALLY_FILLED", 2: "FILLED", 3: "CANCELED", 4: "PENDING_CANCEL", 5: "REJECTED", 6: "EXPIRED"}

    @staticmethod
    def _tr_symbol(symbol: str) -> str:
        clean_sym = symbol.upper()
        if "_" not in clean_sym:
            if clean_sym.endswith("TRY"): clean_sym = clean_sym[:-3] + "_TRY"
            elif clean_sym.endswith("USDT"): clean_sym = clean_sym[:-4] + "_USDT"
            else: clean_sym = clean_sym + "_TRY"
        return clean_sym

    def create_order(self, symbol: str, side: str, type: str, quantity: str = None, price: str = None, timeInForce: str = "GTC",
                     quoteOrderQty: str = None, stopPrice: str = None) -> dict:
        clean_sym = self._tr_symbol(symbol)
        sd, tp = str(side).upper(), str(type).upper()
        if sd not in self.SIDE_CODE or tp not in self.TYPE_CODE:
            raise ValueError(f"Binance TR: desteklenmeyen side/type: {side}/{type}")
        params = {"symbol": clean_sym, "side": self.SIDE_CODE[sd], "type": self.TYPE_CODE[tp], "recvWindow": 60000}
        if tp == "MARKET" and sd == "BUY":
            # Belge: MARKET BUY quoteOrderQty (harcanacak TRY/USDT) ister; adetle alış BORSADA reddedilir -> açıkça hata.
            if not quoteOrderQty:
                raise ValueError("Binance TR MARKET BUY quoteOrderQty ister (adet değil)")
            params["quoteOrderQty"] = str(quoteOrderQty)
        else:
            if quantity is None:
                raise ValueError("Binance TR: quantity zorunlu")
            params["quantity"] = str(quantity)
        if tp in ("LIMIT", "STOP_LOSS_LIMIT", "TAKE_PROFIT_LIMIT", "LIMIT_MAKER"):
            params["price"] = str(price)
            if tp != "LIMIT_MAKER":            # LIMIT_MAKER (post-only) süre koşulu almaz (Binance standardı; gönderilirse reddedilir)
                params["timeInForce"] = self.TIF_CODE.get(str(timeInForce).upper(), 1)
        if tp in ("STOP_LOSS", "STOP_LOSS_LIMIT", "TAKE_PROFIT", "TAKE_PROFIT_LIMIT"):
            # Tetik fiyatı olmadan stop emri borsada reddedilir (eskiden stopPrice hiç gönderilmiyordu)
            if not stopPrice or float(stopPrice) <= 0:
                raise ValueError(f"Binance TR {tp}: stopPrice zorunlu")
            params["stopPrice"] = str(stopPrice)
        data = self._sign_and_request("POST", "/open/v1/orders", params)
        # Borsa reddettiyse (code != 0) HATA fırlat. Eskiden hata yutulup zaman damgasından UYDURMA bir orderId ile 'başarılı'
        # dönülüyordu: ör. NEAR_TRY kısmi satışı 'Incorrect Order Type' ile reddedildi ama yerel defter yarıyı satılmış ve
        # $429 kâr alınmış sandı (coinler borsada kaldı).
        if not isinstance(data, dict) or data.get("code", 0) != 0:
            raise RuntimeError(f"Binance TR emri reddedildi: code={(data or {}).get('code')} msg={(data or {}).get('msg')}")
        order_data = data.get("data") or {}
        oid = order_data.get("orderId") or order_data.get("id")
        if not oid:
            raise RuntimeError(f"Binance TR emir yanıtında orderId yok: {data}")
        order_data["orderId"] = oid
        return order_data


class BinanceBroker(BaseBroker):
    def __init__(self, paper: bool = False, venue: str = None):
        """venue: None = eski davranış (settings.binance_is_tr), "TR" = Binance TR, "GLOBAL" = global Binance (ayrı anahtar).
        TR ve global AYNI ANDA ayrı örnekler olarak yaşar; borsa kararı örnek alanıdır (self.is_tr), genel ayara bakılmaz."""
        super().__init__()
        self.venue = (venue or ("TR" if getattr(settings, "binance_is_tr", False) else "GLOBAL")).upper()
        self.is_tr = self.venue == "TR"
        if venue and self.venue == "GLOBAL":
            self.api_key = getattr(settings, "binance_global_api_key", "") or ""
            self.secret_key = getattr(settings, "binance_global_secret_key", "") or ""
        else:
            self.api_key = settings.binance_api_key
            self.secret_key = settings.binance_secret_key
        
        if getattr(self, "is_tr", False):
            if self.api_key and self.secret_key:
                tr_url = getattr(settings, "binance_tr_base_url", "https://www.binance.tr")
                self.client = BinanceTRClient(self.api_key, self.secret_key, base_url=tr_url)
                self.public_client = self.client
                logger.info(f"🇹🇷 [BINANCE TR] Baglanti saglandi. URL: {tr_url} | Mod: {'PAPER' if paper else 'LIVE'}")
            else:
                logger.warning("[BINANCE TR] API anahtarlari eksik!")
                self.client = None
                self.public_client = None
        else:
            if not Client:
                logger.error("[BINANCE] python-binance kutuphanesi yuklu degil! Testnet simülasyonu devrede.")
                self.client = None

            if not self.api_key or not self.secret_key:
                logger.warning("[BINANCE] API anahtarlari eksik, testnet simülasyonu devrede.")
                self.client = None

            if self.api_key and self.secret_key:
                try:
                    # TLS DOĞRULAMASI AÇIK: eskiden sertifika doğrulaması kapalıydı (API anahtarı imzalı istekler sertifika denetimsiz gidiyordu:
                    # araya giren biri anahtarı/emri görebilirdi). Sertifika sorunu varsa bağlantı HATA verir, sessizce düşmez.
                    req_params = {"timeout": 15}
                    if getattr(settings, "outbound_proxy", None):
                        proxy_url = settings.outbound_proxy
                        req_params["proxies"] = {"http": proxy_url, "https": proxy_url}
                        logger.info(f"[BINANCE] Proxy kullaniliyor: {proxy_url}")
                    # Açık "GLOBAL" örneği yalnız GERÇEK hesapla çalışır (kâğıt kripto iç defterdedir, testnet anahtarı yok)
                    use_testnet = bool(paper) and not venue
                    self.client = Client(self.api_key, self.secret_key, testnet=use_testnet, requests_params=req_params)
                    # Genel fiyat istemcisi standart uç nokta (eskiden .me alan adına gidiyordu: resmî olmayan uç nokta)
                    self.public_client = Client(testnet=use_testnet, requests_params=req_params)
                    logger.info(f"[BINANCE] Baglanti saglandi. Mod: {'PAPER (Testnet)' if paper else 'LIVE'}")
                except Exception as e:
                    logger.error(f"[BINANCE] Baglanti hatasi: {e}")
                    self.client = None
                    self.public_client = None
        
        self.is_paper = paper
        if not self.client and self.is_paper:
            logger.info("[BINANCE] Baglanti olmadigi icin KUSURSUZ SIMULASYON moduna gecildi.")

    def _format_symbol(self, symbol: str) -> str:
        sym = symbol.split(":")[-1]
        sym = sym.replace("/", "").replace("-", "").upper()
        if self.is_tr:
            if "_" in sym:
                return sym
            if sym.endswith("TRY"):
                return f"{sym[:-3]}_TRY"
            if sym.endswith("USDT"):
                # Binance TR'de kullanıcının TRY bakiyesi üzerinden işlem yapılır
                return f"{sym[:-4]}_TRY"
            # Varsayılan Binance TR çifti: _TRY
            return f"{sym}_TRY"
        else:
            if not sym.endswith("USDT") and not sym.endswith("BUSD") and not sym.endswith("BTC"):
                sym = sym + "USDT"
            return sym.upper()
        
    def get_account_balance(self) -> float:
        if not self.client:
            if getattr(self, "is_paper", False):
                return float(settings.base_portfolio_size)
            return 0.0
        try:
            acc = self.client.get_account()
            try_cash = 0.0
            usdt_cash = 0.0
            for bal in acc.get('balances', []):
                asset = bal.get('asset', '').upper()
                if asset == 'TRY':
                    try_cash = float(bal.get('free', 0.0))
                elif asset in ['USDT', 'USDC']:
                    usdt_cash += float(bal.get('free', 0.0))
            if self.is_tr:
                return try_cash if try_cash > 0 else usdt_cash
            return usdt_cash
        except Exception as e:
            logger.error(f"[BINANCE BALANCE] {e}")
            return 0.0
            
    def get_cash_balance(self) -> float:
        return self.get_account_balance()

    def get_open_positions(self) -> list:
        if not self.client:
            return []
        try:
            acc = self.client.get_account()
            is_tr = self.is_tr
            
            # Tüm sembollerin fiyatlarını tek seferde çek (Notional Dust Filter için)
            prices = {}
            try:
                client_to_use = getattr(self, 'public_client', self.client)
                tickers = client_to_use.get_all_tickers()
                for t in tickers:
                    sym = t.get('symbol')
                    p = t.get('price')
                    if sym and p:
                        prices[sym] = float(p)
            except Exception as e:
                logger.warning(f"[BINANCE DUST FILTER] Ticker alınamadı: {e}")
                
            positions = []
            for bal in acc.get('balances', []):
                asset = bal.get('asset', '')
                if asset in ['USDT', 'BUSD', 'USDC', 'TRY', 'TRYOLD', 'TUSD']:
                    continue
                
                free_qty = float(bal.get('free', 0.0))
                locked_qty = float(bal.get('locked', 0.0))
                qty = free_qty + locked_qty
                if qty <= 0:
                    continue   # toz filtresi aşağıda nominal değere göre yapılır (0.0001 BTC ≈ $10 atlanmasın)
                
                symbol = f"{asset}_TRY" if is_tr else f"{asset}USDT"
                
                # Fiyat tespiti
                current_price = 0.0
                if symbol in prices:
                    current_price = prices[symbol]
                else:
                    ticker = self.client.get_symbol_ticker(symbol=symbol)
                    current_price = float(ticker.get('price', 0.0)) if isinstance(ticker, dict) else 0.0
                
                # Toz Filtresi: fiyatı bilinmeyen/0 varlık atlanır (eski 100.0 varsayılanı toz tokenları pozisyon sanıyordu)
                if current_price <= 0:
                    continue
                nominal_val = qty * current_price
                if nominal_val < 10.0:
                    continue
                    
                positions.append({
                    "symbol": symbol,
                    "qty": qty,
                    "free_qty": free_qty,
                    "locked_qty": locked_qty,
                    "current_price": current_price,
                    "asset_class": "crypto",
                    "broker": "BinanceTR" if is_tr else "BINANCE"
                })
            return positions
        except Exception as e:
            logger.error(f"[BINANCE SYNC] Failed to fetch open positions: {e}")
            return []

    def close_position(self, symbol: str, qty: float = None) -> Dict[str, Any]:
        """Pozisyonu kapat: YALNIZ botun pozisyon miktarı (qty) satılır.
        Eskiden: (1) semboldeki TÜM açık emirler iptal ediliyordu -> kullanıcının borsadan verdiği emirler de siliniyordu;
        (2) coinin TÜM serbest bakiyesi satılıyordu -> kullanıcının botla ilgisiz varlığı da satılırdı.
        Binance TR'de qty verilmezse kapatma REDDEDİLİR (yetim/sahipsiz bakiye satılmaz)."""
        if not self.client:
            if getattr(self, "is_paper", False):
                logger.info(f"[BINANCE MOCK] {symbol} pozisyonu sanal olarak kapatildi.")
                return {"status": "success", "order_id": f"MOCK-CLOSE-{symbol}-{int(time.time())}", "details": {}}
            return {"status": "error", "message": "Client not initialized"}
        try:
            sym = self._format_symbol(symbol)
            base_asset = sym.split("_")[0] if "_" in sym else (
                sym[:-4] if sym.endswith("USDT") else (sym[:-3] if sym.endswith(("TRY", "USD")) else sym))
            if qty is None or float(qty) <= 0:
                if getattr(self, "is_tr", False):
                    return {"status": "error", "message": "Binance TR: kapatma miktarı (pozisyon qty) zorunlu; tüm bakiye satılmaz"}
                qty = None
            balance = self.client.get_asset_balance(asset=base_asset)
            free_qty = float((balance or {}).get('free', 0.0) or 0.0)
            locked_qty = float((balance or {}).get('locked', 0.0) or 0.0)
            want = free_qty if qty is None else min(float(qty), free_qty)
            if want <= 0:
                if locked_qty > 0:
                    # Bakiye var ama açık bir emirde KİLİTLİ (ör. kullanıcının borsadan verdiği limit emir). 'ignored' dönmek
                    # çağıranın pozisyonu 'zaten kapanmış' sanıp yerelde kapatmasına yol açardı; coin borsada duruyor.
                    return {"status": "error", "message": f"Bakiye açık emirde kilitli (serbest {free_qty}, kilitli {locked_qty}); kapatma bekletildi"}
                return {"status": "ignored", "message": f"Satılacak serbest bakiye yok (serbest {free_qty})", "free": free_qty}
            info = self.client.get_symbol_info(sym)
            step_size, min_qty = 1.0, 0.0
            for f in info.get('filters', []):
                if f.get('filterType') == 'LOT_SIZE':
                    step_size = float(f.get('stepSize', 1.0))
                    min_qty = float(f.get('minQty', 0.0) or 0.0)
                    break
            precision = int(round(-math.log(step_size, 10), 0)) if step_size < 1.0 else 0
            sell_qty = _floor_step(want, step_size, precision) if step_size > 0 else want
            if sell_qty <= 0 or sell_qty < min_qty:
                if locked_qty >= max(min_qty, 1e-12) and qty is not None and float(qty) > 0:
                    # Serbest kısım toz, asıl miktar bir emirde KİLİTLİ (ör. yeni iptal edilen yedek stopun bakiyesi henüz açılmadı).
                    # 'ignored' dönmek çağıranın pozisyonu satışsız 'kapandı' yazmasına yol açıyordu (2026-10-16 OP_TRY hayalet kapanışları).
                    return {"status": "error", "message": f"Bakiye açık emirde kilitli (serbest {free_qty}, kilitli {locked_qty}); kapatma bekletildi"}
                return {"status": "ignored", "message": f"Miktar lot altında ({sell_qty} < {min_qty})"}
            short = qty is not None and sell_qty < float(qty) * 0.999
            logger.info(f"[BINANCE] Kapatiliyor: {sym} | Miktar: {sell_qty} (pozisyon {qty}, serbest {free_qty})")
            res = self.place_market_order(symbol, "SELL", sell_qty)
            if res.get("status") != "success":
                return {"status": "error", "message": res.get("message", "satış başarısız")}
            exq = float(res.get("executed_qty") or 0.0)
            if short or (qty is not None and exq < float(qty) * 0.999):
                return {"status": "partial", "executed_qty": exq, "order_id": res.get("order_id"),
                        "message": f"{exq} / {qty} satıldı (serbest bakiye {free_qty})"}
            return {"status": "success", "order_id": res.get("order_id"), "executed_qty": exq, "details": res.get("details")}
        except Exception as e:
            logger.error(f"[BINANCE] Kapatma sirasinda hata {symbol}: {e}")
            return {"status": "error", "message": str(e)}

    def _confirm_fill(self, order_id, wait_s: float = 4.0) -> Dict[str, Any]:
        """Market emrinin borsada GERÇEKTEN dolduğunu teyit et (Binance TR). Dönen: {status, executed_qty, executed_quote}.
        Teyit alınamazsa status 'unknown' (çağıran taraf bunu başarı SAYMAZ)."""
        if not getattr(self, "is_tr", False) or not hasattr(self.client, "get_order"):
            return {"status": "FILLED", "executed_qty": None, "executed_quote": None}
        deadline = time.time() + wait_s
        last = {}
        while True:
            try:
                last = self.client.get_order(order_id)
            except Exception as e:
                last = {"error": str(e)}
            st = BinanceTRClient.STATUS.get(int(last.get("status", -99)) if str(last.get("status", "")).lstrip("-").isdigit() else -99, "UNKNOWN")
            if st in ("FILLED", "CANCELED", "REJECTED", "EXPIRED") or time.time() >= deadline:
                break
            time.sleep(0.5)
        exq = float(last.get("executedQty") or 0.0)
        return {"status": st, "executed_qty": exq, "executed_quote": float(last.get("executedQuoteQty") or 0.0), "raw": last}

    def _tr_maker_buy(self, sym: str, quote: float, info: dict, min_notional: float) -> Any:
        """GERÇEK TR ALIŞI, maker (onay kutusu 'maker_orders', admin kararı 17 Eki 2026): en iyi alış fiyatından LIMIT_MAKER (post-only).
        settings.tr_maker_wait_s içinde dolmayan kısım iptal edilir, KALAN tutar piyasa emriyle alınır (fırsat kaçmaz; en kötü giriş gecikmesi
        bekleme süresi kadar). Yalnız GİRİŞ; stop/çıkış her zaman piyasa emri. Dolumlar tr_fill_log'a 'maker'/'taker' etiketiyle yazılır.
        Dönen: None = maker yolu denenmedi/borsaya emir GİTMEDİ (çağıran eski piyasa yoluna devam eder); dict = nihai sonuç.
        Emir gittikten sonra durumu teyit edilemezse piyasa emri VERİLMEZ (çift alış riski) ve hata döner."""
        if not getattr(settings, "tr_maker_entry", False) or not hasattr(self.client, "get_book"):
            return None
        try:
            bid, ask = self.client.get_book(sym)
            bid, ask = float(bid), float(ask)
            if not (0 < bid < ask):
                return None
            tick = step = 0.0
            for f in info.get("filters", []):
                if f.get("filterType") == "PRICE_FILTER":
                    tick = float(f.get("tickSize") or 0)
                elif f.get("filterType") == "LOT_SIZE":
                    step = float(f.get("stepSize") or 0)
            if tick <= 0 or step <= 0:
                return None
            pp = max(0, int(round(-math.log10(tick)))) if tick < 1 else 0
            qp = max(0, int(round(-math.log10(step)))) if step < 1 else 0
            px = float((Decimal(str(bid)) / Decimal(str(tick))).to_integral_value(rounding=ROUND_DOWN) * Decimal(str(tick)))
            qty = _floor_step(quote / px, step, qp)
            if px <= 0 or qty <= 0 or qty * px < min_notional:
                return None
            fmt_px, fmt_q = f"{px:.{pp}f}", (f"{qty:.{qp}f}" if qp > 0 else f"{int(qty)}")
        except Exception as e:
            logger.info(f"[BINANCE TR MAKER] {sym} tahta okunamadı, piyasa emrine geçiliyor: {e}")
            return None
        try:
            order = self.client.create_order(symbol=sym, side="BUY", type="LIMIT_MAKER", quantity=fmt_q, price=fmt_px)
        except Exception as e:
            logger.info(f"[BINANCE TR MAKER] {sym} post-only reddedildi ({e}); piyasa emrine geçiliyor.")
            return None
        oid = order.get("orderId") or order.get("id")
        logger.info(f"[BINANCE TR MAKER] ALIŞ {sym} {fmt_q} @ {fmt_px} (alış {bid} / satış {ask}), emir {oid}; en çok "
                    f"{getattr(settings, 'tr_maker_wait_s', 20.0):g} sn beklenir.")
        fill = self._confirm_fill(oid, wait_s=float(getattr(settings, "tr_maker_wait_s", 20.0) or 20.0))
        if fill["status"] != "FILLED":
            try:
                self.client.cancel_order(sym, oid)
            except Exception as e:
                logger.warning(f"[BINANCE TR MAKER] {sym} iptal isteği hata verdi ({e}); son durum sorgulanıyor.")
            fill = self._confirm_fill(oid, wait_s=3.0)
            if fill["status"] not in ("FILLED", "CANCELED", "EXPIRED", "REJECTED"):
                logger.error(f"[BINANCE TR MAKER] {sym} emir {oid} son durumu teyit edilemedi ({fill['status']}): çift alış riskine karşı "
                             f"piyasa emri VERİLMEDİ. Borsa kontrol edilmeli: {fill.get('raw')}")
                return {"status": "error", "message": f"maker emir {oid} durumu teyit edilemedi ({fill['status']})", "order_id": oid}
        append_fill_log(sym, "BUY", dict(fill, liquidity="maker"))
        mq = float(fill.get("executed_qty") or 0.0)
        mquote = float(fill.get("executed_quote") or 0.0) or mq * px
        total, last_id, status = mq, oid, ("FILLED" if mq > 0 else fill["status"])
        rest = float(Decimal(str(quote - mquote)).quantize(Decimal("0.01"), rounding=ROUND_DOWN))
        if rest >= max(min_notional, 0.01) and rest > quote * 0.02:
            try:
                o2 = self.client.create_order(symbol=sym, side="BUY", type="MARKET", quoteOrderQty=f"{rest:.2f}")
                last_id = o2.get("orderId") or o2.get("id")
                f2 = self._confirm_fill(last_id)
                append_fill_log(sym, "BUY", dict(f2, liquidity="taker"))
                if f2["status"] in ("FILLED", "PARTIALLY_FILLED"):
                    total += float(f2.get("executed_qty") or 0.0)
                    status = f2["status"]
                logger.info(f"[BINANCE TR MAKER] {sym} maker {mq} + piyasa {f2.get('executed_qty')} (kalan {rest:.2f} TRY)")
            except Exception as e:
                logger.error(f"[BINANCE TR MAKER] {sym} kalan {rest:.2f} TRY piyasa alışı başarısız: {e}")
        if total <= 0:
            return {"status": "error", "message": f"emir dolmadı (maker {fill['status']})", "order_id": oid}
        return {"status": "success", "order_id": f"{oid},{last_id}" if last_id != oid else oid, "details": order, "executed_qty": total,
                "fill_status": status, "protected": False, "maker_qty": mq, "maker_price": px}

    def _tr_market_order(self, sym: str, bside: str, qty: float, fmt_qty: str, info: dict) -> Dict[str, Any]:
        """Binance TR piyasa emri. BUY: quoteOrderQty (harcanacak TRY, canlı orta fiyattan; borsa adetle alışı reddeder),
        SELL: quantity. Her ikisinde dolum borsadan teyit edilir; dönen executed_qty GERÇEK dolumdur."""
        if bside == "BUY":
            live = float(self.client.get_symbol_ticker(symbol=sym).get("price", 0) or 0)
            if live <= 0:
                return {"status": "error", "message": f"{sym} TRY fiyatı alınamadı; alış yapılmadı"}
            quote = float((Decimal(str(qty)) * Decimal(str(live))).quantize(Decimal("0.01"), rounding=ROUND_DOWN))
            min_notional = 0.0
            for f in info.get("filters", []):
                if f.get("filterType") in ("NOTIONAL", "MIN_NOTIONAL"):
                    min_notional = float(f.get("minNotional") or 0.0)
                    break
            if quote <= 0 or quote < min_notional:
                return {"status": "error", "message": f"{sym} alış tutarı {quote} TRY asgari işlem tutarının ({min_notional}) altında"}
            maker = self._tr_maker_buy(sym, quote, info, min_notional)
            if maker is not None:
                return maker
            logger.info(f"[BINANCE TR] Piyasa ALIŞ: {sym} ~{fmt_qty} adet, harcanacak {quote:.2f} TRY (fiyat {live})")
            order = self.client.create_order(symbol=sym, side="BUY", type="MARKET", quoteOrderQty=f"{quote:.2f}")
        else:
            order = self.client.create_order(symbol=sym, side="SELL", type="MARKET", quantity=fmt_qty)
        order_id = order.get("orderId") or order.get("id")
        fill = self._confirm_fill(order_id)
        append_fill_log(sym, bside, fill)
        exq = fill["executed_qty"]
        if fill["status"] not in ("FILLED", "PARTIALLY_FILLED") or (exq is not None and exq <= 0):
            logger.error(f"[BINANCE TR] Emir {order_id} borsada DOLMADI ({fill['status']}): {fill.get('raw')}")
            return {"status": "error", "message": f"emir dolmadı: {fill['status']}", "order_id": order_id}
        logger.info(f"[BINANCE TR] Emir doldu: {order_id} {bside} {exq} {sym} ({fill['status']})")
        return {"status": "success", "order_id": order_id, "details": order, "executed_qty": exq,
                "fill_status": fill["status"], "protected": False}

    def place_market_order(self, symbol: str, side: str, qty: float, limit_price: float = None) -> Dict[str, Any]:
        if not self.client:
            if getattr(self, "is_paper", False):
                logger.info(f"[BINANCE MOCK] Sanal Market Emri: {side} {qty} {symbol}")
                return {"status": "success", "order_id": f"MOCK-MKT-{symbol}-{int(time.time())}", "details": {}}
            return {"status": "error", "message": "Client not initialized"}
            
        sym = self._format_symbol(symbol)
        bside = "BUY" if side.upper() in ["BUY", "LONG"] else "SELL"
        
        try:
            logger.info(f"[BINANCE] Emir Gonderiliyor: {bside} {qty} {sym}")
            
            # Miktarı LOT_SIZE'a göre yuvarla
            info = self.client.get_symbol_info(sym)
            step_size = 1.0
            for f in info.get('filters', []):
                if f.get('filterType') == 'LOT_SIZE':
                    step_size = float(f.get('stepSize', 1.0))
                    break
            precision = int(round(-math.log(step_size, 10), 0)) if step_size < 1.0 else 0
            formatted_qty = _floor_step(qty, step_size, precision) if step_size > 0 else qty
            
            if formatted_qty <= 0:
                logger.error(f"[BINANCE] Gecersiz miktar: {qty} -> {formatted_qty}")
                return {"status": "error", "message": "Formatted quantity is 0 or less"}
                
            fmt_qty = f"{formatted_qty:.{precision}f}" if precision > 0 else f"{int(formatted_qty)}"
            
            if getattr(self, "is_tr", False) and bside == "BUY":
                return self._tr_market_order(sym, bside, formatted_qty, fmt_qty, info)

            # Basit piyasa emri
            order = self.client.create_order(
                symbol=sym,
                side=bside,
                type="MARKET",
                quantity=fmt_qty
            )
            order_id = order.get('orderId') or order.get('id')
            fill = self._confirm_fill(order_id)
            exq = fill["executed_qty"]
            if fill["status"] not in ("FILLED", "PARTIALLY_FILLED") or (exq is not None and exq <= 0):
                logger.error(f"[BINANCE] Emir {order_id} borsada DOLMADI ({fill['status']}): {fill.get('raw')}")
                return {"status": "error", "message": f"emir dolmadı: {fill['status']}", "order_id": order_id}
            logger.info(f"[BINANCE] Emir doldu: {order_id} {bside} {exq if exq is not None else fmt_qty} {sym} ({fill['status']})")
            return {"status": "success", "order_id": order_id, "details": order,
                    "executed_qty": exq if exq is not None else float(fmt_qty), "fill_status": fill["status"]}
        except Exception as e:
            logger.error(f"[BINANCE] Emir basarisiz {sym}: {e}")
            return {"status": "error", "message": str(e)}
            
    def place_bracket_order(self, symbol: str, side: str, qty: float, take_profit_price: float, stop_loss_price: float, limit_price: float = None) -> Dict[str, Any]:
        # Binance Spot Bracket order OCO ile yapilir, baslangic icin basit market ile giriyoruz, OCO ile hedef setliyoruz
        if not self.client:
            if getattr(self, "is_paper", False):
                logger.info(f"[BINANCE MOCK BRACKET] Sanal Bracket Emri: {side} {qty} {symbol} | TP: {take_profit_price} SL: {stop_loss_price}")
                return {"status": "success", "order_id": f"MOCK-BRK-{symbol}-{int(time.time())}", "details": {}}
            return {"status": "error", "message": "Client not initialized"}
            
        sym = self._format_symbol(symbol)
        bside = "BUY" if side.upper() in ["BUY", "LONG"] else "SELL"
        
        try:
            logger.info(f"[BINANCE BRACKET] Giris yapiliyor: {sym}")
            
            # Miktarı LOT_SIZE'a göre yuvarla
            info = self.client.get_symbol_info(sym)
            step_size = 1.0
            for f in info['filters']:
                if f['filterType'] == 'LOT_SIZE':
                    step_size = float(f['stepSize'])
                    break
            precision = int(round(-math.log(step_size, 10), 0))
            formatted_qty = _floor_step(qty, step_size, precision)
            
            if formatted_qty <= 0:
                logger.error(f"[BINANCE BRACKET] Gecersiz miktar: {qty} -> {formatted_qty}")
                return {"status": "error", "message": "Formatted quantity is 0 or less"}
                
            fmt_qty = f"{formatted_qty:.{precision}f}" if precision > 0 else f"{int(formatted_qty)}"

            if getattr(self, "is_tr", False):
                # Binance TR'de OCO yok; çıkış bot tarafından yönetilir. Giriş: BUY quoteOrderQty + gerçek dolum teyidi.
                return self._tr_market_order(sym, bside, formatted_qty, fmt_qty, info)

            entry_order = self.client.create_order(
                symbol=sym,
                side=bside,
                type="MARKET",
                quantity=fmt_qty
            )
            
            # Senaryo 3: Parçalı Dolum (Partial Fill) Koruması Bracket Emirler İçin
            if entry_order.get("status") == "PARTIALLY_FILLED":
                executed_qty = float(entry_order.get("executedQty", 0))
                logger.warning(f"🚨 [PARTIAL FILL - BRACKET] {sym} emri kısmen doldu. Kalan kısım asılı kalmaması için otonom olarak devredışı bırakıldı. Yeni Miktar: {executed_qty}")
                # Hacim miktarını gerçekte alınan miktara göre güncelle ki OCO emri kilitlenmesin
                fmt_qty = f"{executed_qty:.{precision}f}" if precision > 0 else f"{int(executed_qty)}"
                
                # Eğer dolum sıfırsa veya çok küçükse işlemi iptal et
                if executed_qty <= 0:
                    logger.error(f"[PARTIAL FILL ERROR] {sym} alınamadı, OCO emri iptal edildi.")
                    return {"status": "error", "message": "Partial fill resulted in zero quantity."}
            
            # Borsalardaki ani kopmalara karşı "Donanımsal Stop" (Hardware OCO)
            oco_ok = False
            try:
                tick_size = 0.01
                for f in info['filters']:
                    if f['filterType'] == 'PRICE_FILTER':
                        tick_size = float(f['tickSize'])
                        break
                
                price_precision = 0
                if tick_size < 1.0:
                    price_precision = int(round(-math.log(tick_size, 10), 0))
                
                # PARİTE ÖLÇEĞİ: Sinyal/TP/SL fiyatları TradingView'in USDT ölçeğinde gelir; emir ise
                # *_TRY çiftine gider. Dönüştürülmezse TP/SL yüzlerce kat yanlış olur (OCO ya reddedilir
                # ya da anında tetiklenir). Güvenilir oran bulunamazsa donanımsal OCO KURULMAZ.
                tp_use, sl_use = float(take_profit_price), float(stop_loss_price)
                if sym.endswith("_TRY") and limit_price and float(limit_price) > 0:
                    live_try = 0.0
                    try:
                        live_try = float(self.client.get_symbol_ticker(symbol=sym).get("price", 0) or 0)
                    except Exception:
                        live_try = 0.0
                    if live_try <= 0:
                        raise RuntimeError("TRY parite fiyatı alınamadı; OCO atlandı (lokal stop devrede).")
                    ratio = live_try / float(limit_price)
                    if abs(ratio - 1.0) > 0.03:
                        tp_use *= ratio
                        sl_use *= ratio
                        logger.info(f"[BINANCE BRACKET] USDT→TRY ölçek oranı {ratio:.4f} uygulandı.")
                    if bside == "BUY" and not (sl_use < live_try < tp_use):
                        raise RuntimeError(f"TP/SL piyasa ({live_try}) ile tutarsız: SL={sl_use} TP={tp_use}; OCO atlandı.")
                take_profit_price, stop_loss_price = tp_use, sl_use

                fmt_tp = f"{round(take_profit_price, price_precision):.{price_precision}f}"
                fmt_sl = f"{round(stop_loss_price, price_precision):.{price_precision}f}"
                
                oco_side = "SELL" if bside == "BUY" else "BUY"
                
                oco_order = self.client.create_oco_order(
                    symbol=sym,
                    side=oco_side,
                    quantity=fmt_qty,
                    price=fmt_tp,
                    stopPrice=fmt_sl,
                    stopLimitPrice=fmt_sl,
                    stopLimitTimeInForce='GTC'
                )
                oco_ok = True
                logger.info(f"[BINANCE BRACKET] OCO Emri başarıyla borsaya iletildi (Donanımsal Stop Güvencesi AKTİF). TP: {fmt_tp}, SL: {fmt_sl}")
            except Exception as oco_e:
                logger.warning(f"[BINANCE BRACKET] OCO emri iletilemedi, lokal stop takibi devrede. Detay: {oco_e}")

            return {"status": "success", "order_id": entry_order.get('orderId'), "details": entry_order,
                    "executed_qty": float(fmt_qty), "protected": oco_ok}
            
        except Exception as e:
            logger.error(f"[BINANCE BRACKET] Hata: {sym} - {e}")
            return {"status": "error", "message": str(e)}

    def update_bracket_orders(self, symbol: str, take_profit_price: float = None, stop_loss_price: float = None) -> Dict[str, Any]:
        if not self.client:
            return {"status": "error", "message": "Client not initialized"}
        if getattr(self, "is_tr", False):
            # Binance TR'de OCO yok: SL/TP bot tarafından market emriyle uygulanır. Eskiden burada semboldeki TÜM açık emirler
            # (kullanıcının borsadan verdikleri dahil) her SL sıkılaşmasında iptal ediliyor, sonra var olmayan OCO çağrılıyordu.
            return {"status": "skipped", "message": "Binance TR: çıkış bot tarafından yönetilir (borsa emri yok)"}
        
        sym = self._format_symbol(symbol)
        try:
            qty = 0.0
            side = "SELL" # Genelde long pozisyonlar oldugu icin stop=sell olur
            
            # Get open orders to find the qty and side (and cancel them)
            open_orders = self.client.get_open_orders(symbol=sym)
            
            if open_orders:
                # Find the stop loss or take profit order to get quantity
                for order in open_orders:
                    if order.get('type') in ['STOP_LOSS_LIMIT', 'LIMIT_MAKER']:
                        qty = float(order.get('origQty', 0))
                        side = order.get('side')
                        break
                        
                # Cancel existing open orders (the old OCO)
                for order in open_orders:
                    self.client.cancel_order(symbol=sym, orderId=order['orderId'])
            else:
                # EGER ACIK EMIR YOKSA (Ornegin market alinmis ve OCO konmamissa)
                # Cuzdan bakiyesinden miktari cek ve sifirdan OCO kur!
                asset = sym.replace("USDT", "").replace("USD", "")
                balance = self.client.get_asset_balance(asset=asset)
                if balance:
                    qty = float(balance.get('free', 0.0))
                    
            if qty == 0.0:
                return {"status": "error", "message": "Could not determine order quantity or balance is 0"}
                
            # Format new prices
            info = self.client.get_symbol_info(sym)
            tick_size = 0.01
            step_size = 1.0
            for f in info['filters']:
                if f['filterType'] == 'PRICE_FILTER':
                    tick_size = float(f['tickSize'])
                elif f['filterType'] == 'LOT_SIZE':
                    step_size = float(f['stepSize'])
            
            price_precision = 0
            if tick_size < 1.0:
                price_precision = int(round(-math.log(tick_size, 10), 0))
                
            qty_precision = 0
            if step_size < 1.0:
                qty_precision = int(round(-math.log(step_size, 10), 0))
                
            fmt_tp = f"{round(take_profit_price, price_precision):.{price_precision}f}"
            fmt_sl = f"{round(stop_loss_price, price_precision):.{price_precision}f}"
            fmt_qty = f"{round(qty - (qty % step_size), qty_precision):.{qty_precision}f}" if qty_precision > 0 else f"{int(qty)}"

            oco_order = self.client.create_oco_order(
                symbol=sym,
                side=side,
                quantity=fmt_qty,
                price=fmt_tp,
                stopPrice=fmt_sl,
                stopLimitPrice=fmt_sl,
                stopLimitTimeInForce='GTC'
            )
            logger.info(f"[BINANCE BRACKET UPDATE] OCO Emri başarıyla güncellendi. Yeni TP: {fmt_tp}, Yeni SL: {fmt_sl}")
            return {"status": "success", "details": oco_order}
            
        except Exception as e:
            logger.error(f"[BINANCE BRACKET UPDATE ERROR] {sym}: {e}")
            return {"status": "error", "message": str(e)}
            
    def get_realtime_prices(self, symbols: List[str]) -> Dict[str, float]:
        client_to_use = getattr(self, 'public_client', self.client)
        if not client_to_use:
            return {}
        try:
            res = {}
            for s in symbols:
                s_clean = s.upper().replace("BINANCE:", "").replace("CRYPTO:", "").replace("/", "").replace("-", "")
                
                # 1. TRY Pariteleri (Binance TR)
                if s_clean.endswith("_TRY") or s_clean.endswith("TRY"):
                    sym = self._format_symbol(s)
                    ticker = client_to_use.get_symbol_ticker(symbol=sym)
                    val = {"price": float(ticker.get('price', 0.0))}
                    res[sym] = val
                    res[s] = val
                    res[s_clean] = val
                else:
                    # 2. USDT / Global Kripto Pariteleri
                    # Binance TR'de USDT çifti bulunmaz; doğrudan global Binance API'sinden USDT fiyatı alınır.
                    # Asla TRY fiyatı USDT çiftine atanmaz (örn: NEARUSDT'ye 236 TRY verilip %4600 saçma kâr üretilmez).
                    usdt_price = 0.0
                    try:
                        r = requests.get(f"https://api.binance.com/api/v3/ticker/price?symbol={s_clean}", timeout=3)
                        if r.status_code == 200:
                            usdt_price = float(r.json().get("price", 0.0))
                    except Exception:
                        pass
                    
                    if usdt_price <= 0:
                        try:
                            r2 = requests.get(f"https://data-api.binance.vision/api/v3/ticker/price?symbol={s_clean}", timeout=3)
                            if r2.status_code == 200:
                                usdt_price = float(r2.json().get("price", 0.0))
                        except Exception:
                            pass
                    
                    # Son Çare Fallback: Binance TR TRY fiyatını USDT/TRY kuruna bölerek USDT fiyatını bul
                    if usdt_price <= 0:
                        try:
                            sym = self._format_symbol(s)
                            ticker = client_to_use.get_symbol_ticker(symbol=sym)
                            try_p = float(ticker.get('price', 0.0))
                            usdt_tk = client_to_use.get_symbol_ticker(symbol="USDT_TRY")
                            usdt_rate = float(usdt_tk.get('price', 0.0) or 0.0)   # kur yoksa 0 -> aşağıda fiyat hesaplanmaz (eski sabit 35.0 ~%30 yanlıştı)
                            if try_p > 0 and usdt_rate > 0:
                                usdt_price = round(try_p / usdt_rate, 4)
                        except Exception:
                            pass
                    
                    if usdt_price > 0:
                        val = {"price": usdt_price}
                        res[s] = val
                        res[s_clean] = val
            return res
        except Exception:
            return {}

