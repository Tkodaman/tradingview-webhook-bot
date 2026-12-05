import json
import time
import random
import urllib.request   # MODÜL DÜZEYİNDE: evren eşitleme iş parçacığı ilk kez içe aktarırsa, aynı anda `import requests` yapan iş parçacıklarıyla
                        # http.client/email modül kilitlerinde KİLİTLENİR (17 Eki: WSS daemon iki gün veri yazmadı). Ortak modüller başta yüklenir.
from typing import List, Dict

class AssetUniverseManager:
    """
    Dinamik Varlık Havuzu Yöneticisi
    Statik listeler yerine yüzlerce varlık arasından hacim, trend ve LLM/ML
    kriterlerine (simüle edilmiş veya gerçek) uyan "mantıklı" varlıkları hedefe kilitler.
    """
    def __init__(self):
        self.last_rotation_time = 0
        self.rotation_interval_seconds = 90  # 90 saniyede bir rotasyon
        self._last_binance_sync_time = 0
        self._binance_sync_interval = 180  # 3 dakikada bir tüm Binance Spot (700+ çift) taranır

        # Aktif hedeflenen havuz (Current targets)
        self.active_crypto_targets: List[str] = []
        self.active_bist_targets: List[str] = []
        self.active_nasdaq_targets: List[str] = []

        # Temel Kurumsal Majörler & Altyapı Varlıkları (Meme coinler tamamen temizlendi)
        self.base_crypto_majors = [
            # Tier-1 Majörler
            "BINANCE:BTCUSDT", "BINANCE:ETHUSDT", "BINANCE:SOLUSDT", "BINANCE:AVAXUSDT", "BINANCE:BNBUSDT", 
            "BINANCE:ADAUSDT", "BINANCE:DOTUSDT", "BINANCE:LINKUSDT", "BINANCE:BCHUSDT", 
            "BINANCE:LTCUSDT", "BINANCE:XRPUSDT", "BINANCE:TRXUSDT", "BINANCE:ATOMUSDT",
            # L1 & L2 Altyapı
            "BINANCE:NEARUSDT", "BINANCE:APTUSDT", "BINANCE:SUIUSDT", "BINANCE:SEIUSDT",
            "BINANCE:TONUSDT", "BINANCE:INJUSDT", "BINANCE:FTMUSDT", "BINANCE:EGLDUSDT",
            "BINANCE:ALGOUSDT", "BINANCE:ICPUSDT", "BINANCE:STXUSDT", "BINANCE:TIAUSDT",
            "BINANCE:KASUSDT", "BINANCE:FLOWUSDT", "BINANCE:POLUSDT", "BINANCE:ARBUSDT", 
            "BINANCE:OPUSDT", "BINANCE:METISUSDT", "BINANCE:MANTAUSDT", "BINANCE:STRKUSDT",
            # AI & DePIN
            "BINANCE:RENDERUSDT", "BINANCE:FETUSDT", "BINANCE:TAOUSDT", "BINANCE:WLDUSDT", 
            "BINANCE:ARUSDT", "BINANCE:FILUSDT", "BINANCE:GRTUSDT", "BINANCE:THETAUSDT",
            # DeFi & RWA & Oracle
            "BINANCE:UNIUSDT", "BINANCE:AAVEUSDT", "BINANCE:MKRUSDT", "BINANCE:CRVUSDT", 
            "BINANCE:ONDOUSDT", "BINANCE:LDOUSDT", "BINANCE:JUPUSDT", "BINANCE:PENDLEUSDT", 
            "BINANCE:DYDXUSDT", "BINANCE:RUNEUSDT"
        ]
        self.master_crypto_universe = list(self.base_crypto_majors)
        self.thin_tier_slots = []
        self.thin_members = set()   # 24 sa hacmi $2M-$5M olup denetimi geçen tüm çiftler (tahta kaydında 'thin' etiketi için)
        
        self.master_bist_universe = [
            "BIST:THYAO", "BIST:ASELS", "BIST:EREGL", "BIST:TUPRS", "BIST:KCHOL",
            "BIST:GARAN", "BIST:AKBNK", "BIST:SISE", "BIST:PETKM", "BIST:BIMAS",
            "BIST:YKBNK", "BIST:SAHOL", "BIST:ISCTR", "BIST:ENKAI", "BIST:PGSUS",
            "BIST:FROTO", "BIST:TOASO", "BIST:TCELL", "BIST:TTKOM", "BIST:EKGYO",
            "BIST:KOZAL", "BIST:KRDMD", "BIST:HEKTS", "BIST:SASA", "BIST:ASTOR",
            "BIST:ALFAS", "BIST:CWENE", "BIST:GESAN", "BIST:EUPWR", "BIST:KONTR"
        ] # 30 assets

        self.master_nasdaq_universe = [
            # Top-Tier Big Tech & Growth
            "NASDAQ:NVDA", "NASDAQ:AAPL", "NASDAQ:MSFT", "NASDAQ:AMZN", "NASDAQ:GOOGL",
            "NASDAQ:GOOG", "NASDAQ:META", "NASDAQ:TSLA", "NASDAQ:AVGO", "NASDAQ:AMD",
            "NASDAQ:COST", "NASDAQ:NFLX", "NASDAQ:TMUS", "NASDAQ:ASML", "NASDAQ:PEP",
            "NASDAQ:LIN", "NASDAQ:CSCO", "NASDAQ:ADBE", "NASDAQ:TXN", "NASDAQ:QCOM",
            
            # High Momentum & AI / Chips
            "NYSE:VRT", "NYSE:EME", "NYSE:GLW", # User-requested targets
            "NASDAQ:AMAT", "NASDAQ:ISRG", "NASDAQ:CMCSA", "NASDAQ:INTU", "NASDAQ:AMGN",
            "NASDAQ:BKNG", "NASDAQ:HON", "NASDAQ:VRTX", "NASDAQ:LRCX", "NASDAQ:PANW",
            "NASDAQ:MU", "NASDAQ:REGN", "NASDAQ:ADP", "NASDAQ:ADI", "NASDAQ:MDLZ",
            "NASDAQ:KLAC", "NASDAQ:SNPS", "NASDAQ:CDNS", "NASDAQ:SBUX", "NASDAQ:INTC",
            "NASDAQ:SMCI", "NASDAQ:ARM", "NASDAQ:MRVL", "NYSE:DELL", "NYSE:HPE", 
            "NASDAQ:WDC", "NASDAQ:STX", "NYSE:ANET", "NYSE:AI", "NYSE:TSM",
            
            # Cloud, Cybersecurity & Software
            "NASDAQ:CRWD", "NASDAQ:PYPL", "NASDAQ:CTAS", "NASDAQ:CSX", "NASDAQ:MAR",
            "NASDAQ:ORLY", "NASDAQ:ABNB", "NASDAQ:MNST", "NASDAQ:NXPI", "NASDAQ:WDAY",
            "NASDAQ:FTNT", "NASDAQ:AEP", "NASDAQ:ROST", "NYSE:PLTR", "NASDAQ:MDB",
            "NASDAQ:ZS", "NASDAQ:DDOG", "NYSE:CRM", "NYSE:NOW", "NASDAQ:TEAM", 
            "NYSE:NET", "NYSE:SNOW", "NYSE:DOCN", "NASDAQ:OKTA", "NASDAQ:ZM", 
            "NYSE:TWLO", "NASDAQ:ROKU", "NYSE:U", "NASDAQ:TTD", "NYSE:PATH",
            
            # FinTech, E-Commerce & Retail
            "NASDAQ:MELI", "NYSE:SHOP", "NYSE:SQ", "NYSE:SPOT", "NYSE:RBLX",
            "NASDAQ:SOFI", "NASDAQ:AFRM", "NYSE:V", "NYSE:MA", "NYSE:AXP",
            "NYSE:JPM", "NYSE:BAC", "NYSE:GS", "NYSE:MS", "NYSE:BLK",
            "NYSE:WMT", "NYSE:TGT", "NYSE:HD", "NYSE:MCD", "NYSE:NKE",
            "NASDAQ:LULU", "NYSE:DIS", "NYSE:SONY", "NYSE:RACE", "NYSE:UBER",
            
            # Crypto-Adjacent & Memes
            "NASDAQ:COIN", "NASDAQ:MSTR", "NASDAQ:MARA", "NASDAQ:RIOT", "NASDAQ:CLSK",
            "NASDAQ:HOOD", "NASDAQ:IREN", "NASDAQ:CIFR", "NASDAQ:HUT", "NASDAQ:GME",
            "NYSE:AMC", "NYSE:RDDT",

            # High-Volatility & Leveraged ETFs (Yüksek beta / erken fırsat)
            "AMEX:SOXL",   # SOXL - 3x Leveraged Semiconductor ETF (çok oynak)
            "AMEX:TQQQ",   # TQQQ - 3x NASDAQ Leveraged ETF
            "AMEX:LABU",   # LABU - 3x Leveraged Biotech ETF
            "AMEX:FNGU",   # FNGU - 3x Big Tech ETF

            # Telecom & Value (Düşük fiyat, yüksek ivme potansiyeli)
            "NYSE:NOK",    # Nokia - Telecom/5G, düşük fiyatlı geniş hacim
            "NASDAQ:ERIC", # Ericsson - 5G Telecom rakibi
            
            # Biotech, Pharma & Health
            "NASDAQ:GILD", "NYSE:LLY", "NYSE:NVO", "NYSE:PFE", "NYSE:MRK",
            "NYSE:ABBV", "NYSE:JNJ", "NASDAQ:BIIB", "NASDAQ:MRNA", "NASDAQ:ILMN",
            "NYSE:UNH", "NYSE:PG",
            
            # EV, Auto, Energy & Industrials
            "NASDAQ:RIVN", "NASDAQ:LCID", "NYSE:F", "NYSE:GM", "NYSE:XOM", 
            "NYSE:CVX", "NYSE:OXY", "NASDAQ:ENPH", "NASDAQ:FSLR", "NASDAQ:SEDG",
            "NASDAQ:SPWR", "NYSE:BA", "NYSE:CAT", "NYSE:GE", "NYSE:LMT",
            "NYSE:RTX", "NYSE:NOC", "NYSE:GD",
            
            # Indexes / ETFs (For Macro Baseline)
            "NASDAQ:QQQ", "AMEX:SPY", "AMEX:DIA", "AMEX:IWM",

            # === +5 YENI NASDAQ (Yuksek Momentum & Buyume) ===
            "NASDAQ:HIMS",   # HIMS - Saglik/wellness, guclu momentum trendi
            "NASDAQ:APP",    # AppLovin - AI reklam motoru, 2024-25 en iyi hisse
            "NASDAQ:SOUN",   # SoundHound AI - AI ses teknolojisi, spekulatif yuksek beta
            "NYSE:JOBY",     # JOBY Aviation - eVTOL/ucen taksi, buyuk kurumsal ilgi
            "NYSE:WOLF",     # Wolfspeed - Sic karbur yari iletken, EV/AI chip
        ] # 165+ Mega & Volatile US Stocks

        self.target_crypto_count = 80  # Kripto tarama listesi tam 80 aktif varlık (Altın Oran: Derin Kurumsal Likidite)
        self.target_bist_count = 20    # BIST 30 içinden en iyi 20
        self.target_nasdaq_count = 80  # 165+ NASDAQ içinden hacmi ve skoru en iyi 80'i yarışır
        self._score_cache = {}

    def _is_meme_or_junk(self, symbol: str) -> bool:
        """
        KESİN MEME COIN VE ÇÖP TOKEN KALKANI (Kullanıcı Direktifi):
        Binance'teki tüm meme coinler, tap-to-earn (oyun) ve spekülatif junk tokenleri
        veri akışından ve analiz havuzundan %100 eler.
        """
        s = symbol.upper()
        if not s.endswith("USDT"):
            return True
        base = s[:-4]
        
        # 1. 1000* tokenler (1000SATS, 1000BONK, 1000CAT, 1000RATS, 1000PEPE vb.)
        if base.startswith("1000") or base.startswith("1M"):
            return True
            
        # 2. Kaldıraçlı ve stabilcoin filtreleri
        if any(base.endswith(x) for x in ["UP", "DOWN", "BEAR", "BULL", "3S", "3L", "5S", "5L"]):
            return True
        if base in {"USD", "USDC", "FDUSD", "TUSD", "BUSD", "EUR", "DAI", "TRY", "PAXG", "USD1", "AEUR"}:
            return True
            
        # 3. Bilinen tüm meme, tap-to-earn ve spekülatif token kara listesi
        explicit_memes = {
            "DOGE", "SHIB", "PEPE", "WIF", "BONK", "FLOKI", "MEME", "BOME", "PEOPLE",
            "TURBO", "NEIRO", "BABYDOGE", "POPCAT", "BRETT", "MEW", "TRUMP", "MUBARAK",
            "SATS", "RATS", "MYRO", "SLERF", "LADYS", "CAT", "DOGS", "PONKE", "GIGA",
            "SPX", "MOG", "SUNDOG", "ACT", "PNUT", "GOAT", "MOODENG", "PUMP", "CHILL",
            "CHILLGUY", "LUCE", "HIPPO", "PENGU", "AI16Z", "VIRTUAL", "CHEEMS", "TROY",
            "NOT", "HMSTR", "CATI", "LUNC", "USTC", "FTT", "COW", "THE", "BANANA", "PIG",
            "MOON", "ELON", "KISHU", "AKITA", "SAFEMOON", "WOJAK", "CHIN", "BIAO", "TST",
            "QUICK", "BROCCOLI", "DUCK", "COCK", "BONE", "LEASH", "BADGER", "SAMO", "GROK",
            "CORGIAI", "BABY", "AIDOGE", "SILLY", "WEN", "TOSHI", "DEGEN", "NORMIE", "KEYCAT"
        }
        if base in explicit_memes:
            return True
            
        # 4. Desen eşleşmeleri (Meme / hayvan / şaka kökleri)
        meme_patterns = [
            "INU", "DOGE", "SHIB", "PEPE", "CAT", "PUPPY", "FROG", "MEME", "PUMP", "MOON",
            "BABY", "ELON", "RATS", "SATS", "WOJAK", "CHILL"
        ]
        for p in meme_patterns:
            if p in base:
                return True
                
        return False

    def _thin_slot_count(self) -> int:
        """İnce katman yuva sayısı: gölge arenanın kapanmış ince işlemlerinin ölçülmüş net getirisine göre (kanıt yoksa temel kota)."""
        from services.data_ingestion import liquidity_tier
        try:
            from services.engine.darwin_arena_rotation import darwin_arena_rotation as _arena
            nets = [p.get("net_pct") for p in list(_arena.closed_picks) if p.get("thin")]
            return liquidity_tier.slots_for(nets)
        except Exception:
            return liquidity_tier.THIN_MAX_SLOTS

    def _refresh_dynamic_binance_universe(self):
        """
        KURUMSAL BİNANCE SPOT ETKİLEŞİMİ (Meme Coinler Filtrelendi):
        Binance REST API'den anlık 24h ticker çeker:
        1. quoteVolume >= $5M (Yüksek likidite ve gerçek kurumsal derin hacim barajı); $2M-$5M arası çiftler makas+işlem denetimiyle ince katman yuvalarına
        2. Stablecoin, kaldıraçlı ve TÜM MEME COINLERİ eler.
        3. En iyi 25 Taze Kırılım + En yüksek hacimli 25 Altyapı devini alır.
        4. Base majörlerle birleştirerek tam 80 varlıklı temizlenmiş kurumsal yarış havuzuna dönüştürür.
        """
        now = time.time()
        if now - self._last_binance_sync_time < self._binance_sync_interval:
            return
        self._last_binance_sync_time = now
        
        def _worker():
            try:
                import urllib.request
                import json
                from core.logger import logger
                
                req = urllib.request.Request(
                    "https://api.binance.com/api/v3/ticker/24hr",
                    headers={"User-Agent": "Mozilla/5.0"}
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    
                # Ana havuz: $5M+ (Derin Kurumsal Likidite). İnce katman: $2M-$5M, makas + işlem sayısı denetiminden geçenler (liquidity_tier).
                from services.data_ingestion import liquidity_tier
                split = liquidity_tier.split_pairs(data, self._is_meme_or_junk)
                valid_pairs = split["main"]
                thin_candidates = split["thin"]

                if not valid_pairs:
                    return

                # 1. Taze Kırılım & Sağlıklı Momentum Koridoru:
                fresh_gainers = [p for p in valid_pairs if 0.8 <= p["chg"] <= 8.5]
                fresh_gainers.sort(key=lambda x: x["vol"] * (1.0 + x["chg"] / 10.0), reverse=True)
                selected_gainers = fresh_gainers[:25]

                # 2. Kurumsal Hacim Devleri (Top Volume):
                healthy_vol = [p for p in valid_pairs if -3.0 <= p["chg"] <= 12.0]
                healthy_vol.sort(key=lambda x: x["vol"], reverse=True)
                selected_vol_kings = healthy_vol[:25]

                discovered_symbols = set()
                for g in selected_gainers:
                    discovered_symbols.add("BINANCE:" + g["symbol"])
                for v in selected_vol_kings:
                    discovered_symbols.add("BINANCE:" + v["symbol"])

                # İnce likidite katmanı: en çok THIN_MAX_SLOTS yuva, ana havuzda zaten olanlar sayılmaz
                thin_syms = ["BINANCE:" + p["symbol"] for p in liquidity_tier.pick_thin(thin_candidates, self._thin_slot_count())]
                self.thin_tier_slots = thin_syms
                self.thin_members = {"BINANCE:" + p["symbol"] for p in thin_candidates}

                # Base majörlerle birleştir, sırala ve tam 80 varlığa sabitle
                combined = list(set(self.base_crypto_majors).union(discovered_symbols))
                
                # Likiditeye göre önceliklendirerek tam 80 varlığa hafiflet
                vol_map = {p["symbol"]: p["vol"] for p in valid_pairs + thin_candidates}
                combined.sort(key=lambda s: vol_map.get(s.replace("BINANCE:", ""), 0), reverse=True)
                # SIÇRAMA YUVALARI: 24 sa hacme göre kesim yeni sıçrayanı (METIS tipi) tam o anda dışarıda bırakıyordu. Tüm likit
                # çiftlerin son 1 SAATİ ölçülür; radar eşiğini geçenler (en çok 10) havuza girer ve yarışta değerlendirilir.
                surge_syms = []
                try:
                    from services.data_ingestion import surge_scanner
                    surge_syms = ["BINANCE:" + p["symbol"] for p in surge_scanner.scan(valid_pairs + thin_candidates)]
                except Exception as _se:
                    logger.warning(f"[SIÇRAMA TARAYICI] {_se}")
                # İnce katman yuvaları 24 sa hacim sıralamasında kesilmesin diye sıçrama yuvaları gibi ayrılır; mükerrer olanlar tek sayılır
                tail = surge_syms + [t for t in thin_syms if t not in surge_syms]
                head = [s for s in combined if s not in tail]
                self.master_crypto_universe = head[:80 - len(tail)] + tail
                self.surge_slots = surge_syms
                if surge_syms:
                    logger.info(f"⚡ [SIÇRAMA YUVALARI] Son 1 saatte hacimle sıçrayan {len(surge_syms)} varlık yarış havuzuna alındı: "
                                f"{', '.join(s.replace('BINANCE:', '') for s in surge_syms)}")
                if thin_syms or split["thin_rejected"]:
                    logger.info(f"🔬 [İNCE LİKİDİTE KATMANI] $2M-$5M: {len(thin_candidates)} çift denetimi geçti, {len(thin_syms)} yuva: "
                                f"{', '.join(t.replace('BINANCE:', '') for t in thin_syms) or '-'} | elenen: {split['thin_rejected']}")
                logger.info(f"⚡ [BİNANCE KURUMSAL HAVUZ] $5M Hacim Barajı: Meme coinler temizlendi, 700+ çift tarandı: {len(discovered_symbols)} dinamik altyapı lideri havuza eklendi! (Toplam taranan havuz: {len(self.master_crypto_universe)})")
            except Exception as e:
                from core.logger import logger
                logger.warning(f"[BİNANCE DİNAMİK HAVUZ] Senkronizasyon hatası: {e}")

        import threading
        threading.Thread(target=_worker, daemon=True, name="BinanceUniverseSync").start()

    def _early_entry_score(self, ticker: str) -> float:
        """
        STANDART ÇOKLU FAKTÖR ROTASYON SKORU
        """
        try:
            from services.data_ingestion.tradingview_live_client import tradingview_live_client
            sym = ticker.split(":")[-1]
            cached = {
                **tradingview_live_client.cached_us_data,
                **tradingview_live_client.cached_tr_data,
                **tradingview_live_client.cached_crypto_data
            }
            d = cached.get(sym)
            if not d:
                return 50.0  # Veri yoksa nötr puan ver

            rsi        = float(d.get("rsi", 50))
            vol_ratio  = float(d.get("volume_ratio", 1.0) or 1.0)
            chg        = float(d.get("change_pct", 0.0))
            ema_gc     = bool(d.get("ema_golden_cross", False))
            cmf        = float(d.get("cmf", 0.0))
            adx        = float(d.get("adx", 20.0))
            macd       = float(d.get("macd", 0.0))
            supertrend = bool(d.get("supertrend_bullish", True))
            price_val  = float(d.get("price", 0.0) or 0.0)
            high_val   = float(d.get("high", 0.0) or price_val)
            low_val    = float(d.get("low", 0.0) or price_val)

            score = 50.0  # Taban puan

            # 🧬 DARWIN GLADYATÖR ARENASI EVRİMSEL GEN ÇARPANLARI
            try:
                from services.engine.darwin_tournament_engine import darwin_tournament_engine
                genes = darwin_tournament_engine.get_ranking_genes()
            except Exception:
                genes = {"xr_weight_mult": 1.0, "cmf_weight_mult": 1.0, "vol_weight_mult": 1.0, "vcp_weight_mult": 1.15, "fomo_penalty_mult": 1.0, "bearish_defier_weight_mult": 1.25}
            
            xr_m = genes.get("xr_weight_mult", 1.0)
            cmf_m = genes.get("cmf_weight_mult", 1.0)
            vol_m = genes.get("vol_weight_mult", 1.0)
            vcp_m = genes.get("vcp_weight_mult", 1.15)
            fomo_m = genes.get("fomo_penalty_mult", 1.0)
            defier_m = genes.get("bearish_defier_weight_mult", 1.25)

            # ── 1. RSI: Tüm güçlü bantlar adil değerlendirilir ─────────
            if 48.0 <= rsi <= 66.0:  score += 15.0   # İdeal ivme ve koşu alanı
            elif 38.0 <= rsi < 48.0: score += 10.0   # Toparlanma / Dip akümülasyon
            elif 66.0 < rsi <= 74.0: score +=  5.0   # İvme devam ama dikkat
            elif rsi > 76.0:         score -= (20.0 * fomo_m)   # 🛑 Aşırı şişmiş / Doymuş (Direnç Reddi Riski)
            elif rsi < 30.0:         score -= 15.0   # 🩸 Serbest düşüş

            # ── 2. Hacim Kalitesi & Para Akışı (Anti-Hacim Çekilmesi Kalkanı) ──
            # Kural: Yalnızca kurumsal para girişi (CMF > 0) ile desteklenen hacim ödüllendirilir!
            if vol_ratio >= 1.5:
                if cmf > 0.08:
                    score += (25.0 * vol_m)  # Kurumsal gerçek alım hacmi
                elif cmf > 0.02:
                    score += (15.0 * vol_m)  # Organik hacim
                elif cmf < -0.05:
                    score -= 25.0  # 🚨 HACİM ÇEKİLMESİ / DUMP RİSKİ: Hacim yüksek ama para çıkıyor!
                else:
                    score += (5.0 * vol_m)   # Nötr hacim artışı
            elif vol_ratio >= 1.0:
                if cmf > 0.05:
                    score += (10.0 * vol_m)
                elif cmf < -0.05:
                    score -= 12.0
            elif vol_ratio < 0.6:
                score -= 15.0  # Ölü tahta / Hacimsiz

            # ── 2.5. Taker Orderbook X-Ray (Mal Dağıtımı & Gerçek Alıcı Kalkanı) ──
            xray_val = float(d.get("xray_ratio", 1.0) or 1.0)
            if xray_val <= 0.85 and chg >= 0:
                score -= (30.0 * fomo_m)  # 🚨 SİNSİ BALİNA BOŞALTIMI: Fiyat yeşil ama emir defteri kıpkırmızı!
            elif xray_val >= 1.20:
                score += (15.0 * xr_m)  # 💎 KURUMSAL TAKER ALIMI: Emir defteri süpürülüyor!

            # ── 2.8. VCP (Volatilite Daralması & STX Şablonu Bonusu) ──
            # [KONSEY DÜZELTMESİ Ajan-2]: CMF >= -0.02 kapısı eklendi.
            # CMF negatif olan sıkışma = dağıtım sıkışması (distribution squeeze), gerçek birikimli yay değil!
            # Bu değişken hem _early_entry_score'da hem market_router coiled_spring'de çifte ödülü engeller.
            if low_val > 0 and high_val > low_val and cmf >= -0.02:
                rng_spread = (high_val - low_val) / low_val
                if rng_spread <= 0.085 and vol_ratio >= 0.8:
                    score += (12.0 * vcp_m)  # 💎 VCP SIKIŞMASI: Yay gergin, patlama potansiyeli!

            # ── 3. MACD ve EMA Onayı ──────────────────────────────────
            if macd >= 0.0: score += 8.0
            if ema_gc:      score += 12.0
            elif supertrend: score += 5.0

            # ── 4. CMF Kurumsal Para Girişi Saf Katkısı ───────────────
            if cmf > 0.15:    score += (12.0 * cmf_m)
            elif cmf > 0.05:  score += (6.0 * cmf_m)
            elif cmf < -0.10: score -= 12.0

            # ── 5. ADX: Trend Gücü (Anti-Zaman Aşımı Kalkanı) ─────────
            if adx >= 28.0:
                score += 10.0  # Güçlü trend aktif, hareket hızlı olur
            elif adx >= 20.0:
                score += 5.0   # Trend başlıyor
            elif adx < 16.0 and vol_ratio < 0.9:
                score -= 15.0  # ⏳ ZAMAN AŞIMI RİSKİ: Piyasa ölü ve yatay, testerede takılma riski!

            # ── 6. Fiyat Momentumu & Erken Giriş Disiplini ────────────
            # İdeal patlama koridoru: %0.8 ile %4.5 arası (treni kaçmamış)
            if 0.8 <= chg <= 4.5:
                score += 15.0  # 🚀 İDEAL ERKEN DÖNEM: Tren kalkıyor, geç kalınmamış!
            elif 4.5 < chg <= 8.0:
                score += 6.0   # Momentum var ama olgunlaşıyor
            elif chg > 15.0:
                score -= (30.0 * fomo_m)  # 🛑 AŞIRI DOYMUŞ / FOMO: +%15 üstü, tepeye oturma riski!
            elif chg > 8.0:
                score -= (15.0 * fomo_m)  # Geç kalınmış / Tepeden alım tuzağı
            elif -1.5 <= chg < 0.8:
                score += (5.0 * vcp_m)   # Sıkışma / Yay gerilme bölgesi
            elif chg < -3.0:
                score -= 20.0  # Serbest düşüş / Kanama

            # ── 7. Direnç Mesafesi & Likidite Boşluğu (Anti-Direnç Reddi Kalkanı) ──
            if high_val > low_val and price_val > 0:
                pos_in_range = (price_val - low_val) / (high_val - low_val)
                if pos_in_range > 0.88:
                    # Fiyat günün zirvesinin tam dibinde sıkışmış (%88+ zirveye yakın)
                    score -= (22.0 * fomo_m)  # 🧱 DİRENÇ REDDİ TUZAĞI: Önünde tavan var, R/R çok kötü!
                elif 0.30 <= pos_in_range <= 0.70:
                    # Önünde direnç mesafesi açık, ideal koşu koridoru
                    score += 15.0  # 🎯 LİKİDİTE BOŞLUĞU: Önü açık, temiz R/R!
                elif pos_in_range < 0.20:
                    if cmf > 0.05:
                        score += 10.0  # Dipte akümülasyon
                    else:
                        score -= 8.0   # Düşen bıçak riski

            # ── 8. AYIDA YEŞİLLENENLER (BEARISH DEFIERS / RELATIVE STRENGTH ALPHA) ──
            # Kural: Piyasa genelinde satış/çöküş varken (BTC < -0.5% veya SPY/QQQ < -0.5%),
            # bağımsız güç gösterip yeşilde durabilen (chg > +0.3%) ve hacmi olan varlıklar
            # kurumsal koruma altında kabul edilir ve ekstra sıralama puanı alır!
            benchmark_sym = "BTCUSDT" if "USDT" in sym else ("QQQ" if ("NASDAQ:" in ticker or "NYSE:" in ticker) else "XU100")
            bench_data = cached.get(benchmark_sym, {})
            bench_chg = float(bench_data.get("change_pct", 0.0) or 0.0)
            
            if bench_chg < -0.5 and chg > 0.3:
                # Piyasa kan kaybederken bu varlık bağımsız yükseliyor!
                if vol_ratio >= 1.0 or cmf > 0.02:
                    score += (10.0 * defier_m)  # 🛡️ AYIDA YEŞİLLENEN: Göreceli Güç Alfası! (+10 * defier_m ~= +13.75 Puan)
                else:
                    score += (5.0 * defier_m)

            return score

        except Exception:
            return 50.0

    # Geriye dönük uyumluluk için alias
    def _momentum_score(self, ticker: str) -> float:
        return self._early_entry_score(ticker)

    def _early_alert_watchlist(self) -> list:
        """
        Her rotasyonda tüm master universe'i tarayarak ERKEN sinyal veren
        sembolleri tespit et ve log'a yaz.
        Önbelleğe alınmış skorları kullanarak çift hesaplama yükünü sıfırlar.
        """
        from core.logger import logger
        all_candidates = []

        for ticker in (self.master_crypto_universe +
                       self.master_bist_universe +
                       self.master_nasdaq_universe):
            sc = self._score_cache.get(ticker, self._early_entry_score(ticker))
            if sc >= 55.0:
                all_candidates.append((ticker.split(":")[-1], round(sc, 1)))

        all_candidates.sort(key=lambda x: x[1], reverse=True)

        if all_candidates:
            top5 = all_candidates[:5]
            
            try:
                from services.risk_engine.reversal_engine import reversal_engine
                reversal_targets = [r.split(":")[-1] for r in reversal_engine.target_symbols]
            except Exception:
                reversal_targets = []
                
            formatted_top5 = []
            for s, sc in top5:
                if s in reversal_targets:
                    formatted_top5.append(f"🟣 {s}(skor={sc} DİP)")
                else:
                    formatted_top5.append(f"{s}(skor={sc})")

            logger.info(
                "[ERKEN RADAR] Top-5 erken giris adayi: "
                + " | ".join(formatted_top5)
            )
        return all_candidates

    def _force_rotation(self):
        """
        ERKEN TESPITCI Oncelikli Rotasyon
        Yukseldikten sonra degil — yukselmeden ONCE olan varliklari one alir.
        Her 90 saniyede bir calisir.
        """
        from core.logger import logger
        self.last_rotation_time = time.time()
        self._score_cache = {}  # Her rotasyonda skor önbelleğini yenile

        # 1. BİNANCE SENKRONİZASYONU: 700+ çift taranıp en elit altyapı çiftleri havuza çekilir (Meme filtreli)
        self._refresh_dynamic_binance_universe()

        def sort_by_early_entry(universe: list) -> list:
            try:
                def _get_cached_score(t):
                    if t not in self._score_cache:
                        self._score_cache[t] = self._early_entry_score(t)
                    return self._score_cache[t]

                scored = [(t, _get_cached_score(t)) for t in universe]
                scored.sort(key=lambda x: x[1], reverse=True)
                return [t for t, _ in scored]
            except Exception:
                shuffled = list(universe)
                random.shuffle(shuffled)
                return shuffled

        sorted_crypto = sort_by_early_entry(self.master_crypto_universe)
        self.active_crypto_targets = sorted_crypto[:self.target_crypto_count]

        # --- ADMIN İÇİN PİYASA SAATİ AJANI (Sahte veri ve ölü borsa engelleme) ---
        from datetime import datetime, timezone, timedelta
        now_utc = datetime.now(timezone.utc)
        trt_time = now_utc + timedelta(hours=3)
        hour = trt_time.hour
        
        # BIST: 10:00 - 18:00 arası açıktır
        is_bist_open = 10 <= hour < 18
        if is_bist_open:
            sorted_bist = sort_by_early_entry(self.master_bist_universe)
            self.active_bist_targets = sorted_bist[:self.target_bist_count]
        else:
            # PİYASA KAPALI: Sadece izleme için listeyi sabit tut, boş array gönderme (TradingView tüm borsayı çeker yoksa)
            self.active_bist_targets = self.master_bist_universe[:self.target_bist_count]
            
        # BIST TAM LİSTE YARIŞI: tüm BIST taramasının ilk adayları canlı listeye eklenir (BIST yalnız simülasyon; gerçek emir yok)
        if is_bist_open:
            try:
                from services.engine.bist_full_race import bist_full_race
                for t in bist_full_race.top_tickers():
                    if t not in self.active_bist_targets:
                        self.active_bist_targets.append(t)
            except Exception:
                pass
        if "BIST:XU100" not in self.active_bist_targets: self.active_bist_targets.append("BIST:XU100")
            
        # NASDAQ: 16:30 - 23:00 arası açıktır (Kış saati 17:30)
        is_nasdaq_open = 16 <= hour < 23
        if is_nasdaq_open:
            sorted_nasdaq = sort_by_early_entry(self.master_nasdaq_universe)
            self.active_nasdaq_targets = sorted_nasdaq[:self.target_nasdaq_count]
        else:
            # PİYASA KAPALI: Listeyi sabit tut, boş array gönderme
            self.active_nasdaq_targets = self.master_nasdaq_universe[:self.target_nasdaq_count]
            
        if "NASDAQ:QQQ" not in self.active_nasdaq_targets: self.active_nasdaq_targets.append("NASDAQ:QQQ")
        # MACRO HEDGE / VIX SHIELD (Korku Endeksi)
        if "CBOE:VIX" not in self.active_nasdaq_targets: self.active_nasdaq_targets.append("CBOE:VIX")
        # Benchmark'larin her zaman izlenmesi
        if "BINANCE:BTCUSDT" not in self.active_crypto_targets:
            self.active_crypto_targets.append("BINANCE:BTCUSDT")
            
        # DİP AVCISI HEDEFLERİNİ SABİTLE (Onlar düşerken puanları azaldığı için listeden düşmemeliler)
        try:
            from services.risk_engine.reversal_engine import reversal_engine
            for t in reversal_engine.target_symbols:
                if t.startswith("BINANCE:") and t not in self.active_crypto_targets:
                    self.active_crypto_targets.append(t)
                elif t.startswith("NASDAQ:") and t not in self.active_nasdaq_targets:
                    self.active_nasdaq_targets.append(t)
                elif t.startswith("BIST:") and t not in self.active_bist_targets:
                    self.active_bist_targets.append(t)
        except Exception:
            pass

        # YARIŞ LİSTESİ TABLOSU (Admin Scoreboard)
        logger.info(f"📊 [DİNAMİK YARIŞ LİSTESİ] Kripto: {len(self.active_crypto_targets)} aktif | NASDAQ: {'Açık' if is_nasdaq_open else 'KAPALI (Filtrelendi)'} | BIST: {'Açık' if is_bist_open else 'KAPALI (Filtrelendi)'}")

        # Erken uyari radar taramasi — top-5'i logla
        self._early_alert_watchlist()

    def get_active_tickers(self) -> Dict[str, List[str]]:
        now = time.time()
        if now - self.last_rotation_time > self.rotation_interval_seconds:
            self._force_rotation()

        return {
            "CRYPTO": self.active_crypto_targets,
            "BIST": self.active_bist_targets,
            "NASDAQ": self.active_nasdaq_targets
        }

asset_universe_manager = AssetUniverseManager()

