from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, field_validator
from typing import List, ClassVar, Dict, Tuple
import json
import os

TRADING_MODE_STATE_FILE = "trading_mode_state.json"
RISK_MODE_STATE_FILE = "risk_mode_state.json"

class Settings(BaseSettings):
    passphrase: str
    # GÜVENLİ VARSAYILAN: PAPER. (Eski varsayılan LIVE idi: .env'de TRADING_MODE unutulursa
    # ve trading_mode_state.json yoksa bot gerçek parayla başlıyordu.)
    trading_mode: str = "PAPER" # PAPER | LIVE | SIMULATION
    @field_validator("trading_mode", mode="before")
    @classmethod
    def _norm_trading_mode(cls, v):
        """'live', ' Live ' vb. -> 'LIVE'. Tanınmayan değer GÜVENLİ varsayılana (PAPER) düşer
        (eskiden küçük harfli 'live' is_paper=False yapıp router'da 'Unknown TRADING_MODE' ile pozisyonu yetim bırakıyordu)."""
        m = str(v or "PAPER").strip().upper()
        return m if m in ("PAPER", "LIVE", "SIMULATION") else "PAPER"

    active_broker: str = "ALPACA" # ALPACA, INTERACTIVE_BROKERS, MIDAS
    allowed_ips: str = "127.0.0.1,localhost,testclient,52.89.214.238,34.212.75.30,54.218.53.128,52.32.178.7,192.168.49.1"
    crypto_paper_budget: float = 2000.0
    flash_rank_priority: bool = True           # 18 Eki: flash adayları DYL'de önce sıralanır, 'geç kalınmış' dışlaması flash'a uygulanmaz (FLASH_RANK_PRIORITY=false ile geri alınır)
    opportunity_runway_min: float = 4.0        # Fırsat hattı 'yol' koşulu eşiği (%). Varsayılan 4.0 = eski davranış; düşürme kararı kanıta bağlı (tahta yol kovaları)
    crypto_max_positions: int = 6              # ESKİ ayar (.env'de CRYPTO_MAX_POSITIONS=6 bunu ezer); kâğıt kotası için paper_crypto_max_positions kullanılır
    paper_crypto_max_positions: int = 8        # KÂĞIT kripto defteri eşzamanlı pozisyon (kullanıcı kararı 2026-10-15; gerçek Binance TR ayrı: tr_live_max_positions)
    trusted_proxy_ips: str = "127.0.0.1,localhost,192.168.49.1"
    webhook_security_token: str = ""
    
    # Alpaca API Credentials
    alpaca_api_key: str = ""
    alpaca_secret_key: str = ""
    alpaca_extended_hours: bool = True # Piyasa öncesi ve sonrası işlemler aktif
    
    # Binance API Credentials
    binance_api_key: str = ""
    binance_secret_key: str = ""
    binance_is_tr: bool = True
    binance_tr_base_url: str = "https://www.binance.tr"
    binance_tr_max_positions: int = 4 # Binance TR maksimum eşzamanlı aktif pozisyon kotası
    # Panel/API erişim koruması (core/access_guard.py): şifre tanımlıysa tüm istekler HTTP Basic ister (localhost ve /webhook muaf).
    # Boşsa koruma KAPALI. Dinamik IP kullanıldığı için IP beyaz listesi yerine kimlikle korunur.
    dashboard_user: str = "admin"
    dashboard_password: str = ""
    # --- GLOBAL Binance (aşama 1, 2026-10-16): ayrı anahtar, ayrı broker örneği (get_broker("BINANCE_GLOBAL")). Varsayılan KAPALI.
    # Anahtar yalnız VPS .env'ine yazılır (BINANCE_GLOBAL_API_KEY / BINANCE_GLOBAL_SECRET_KEY): yalnız spot, ÇEKİM KAPALI, IP kısıtlı.
    # Aşama 1'de hiçbir emir global'e YÖNLENDİRİLMEZ; yalnız salt okunur sağlık kontrolü (services/broker/global_health.py).
    binance_global_api_key: str = ""
    binance_global_secret_key: str = ""
    binance_global_enabled: bool = False
    outbound_proxy: str | None = None

    # --- Binance TR GERÇEK giriş politikası (kullanıcı kararı 2026-10-15; global Binance açılana kadar) ---------------
    # Yalnız ölçülmüş 'muazzam' tetik + varlığın Binance TR'de TRY çifti VARSA + net hedef >= tr_live_min_net_tp_pct iken GERÇEK emir.
    # BÜTÇEYİ BOT YÖNETİR (kullanıcı kararı): tavan tr_live_budget_try TL; gerçek serbest TRY bakiyesi daha azsa ona göre dinamik
    # (tr_live_reserve_pct komisyon/kayma payı bırakılır). Kaç varlığa girileceği ve bölüşüm fırsat kalitesine göre dinamik;
    # tr_live_max_positions SERT üst sınırdır, tek varlığa en çok tr_live_max_single_pct %. Diğer her kripto kâğıt defterinde kalır
    # (crypto_paper_budget $, paper_crypto_max_positions pozisyon). Kapatmak için TR_LIVE_ENTRIES=false.
    # Global Binance anahtarı etkinleşince öncelik global'e geçecek, TR yedek kalacak (şimdilik yalnız TR gerçek).
    # 25 Eki admin kararı: Binance TR GERÇEK alım yalnız ADMIN kontrolünde -> varsayılan KAPALI (fail-closed). 17 Eki kanıt kapısı kararı
    # 'uygulandı' görünüyordu ama .env satırı kaybolmuş, canlı değer True kalmıştı. Kâğıt otonom (global kripto + NASDAQ/Alpaca) etkilenmez.
    tr_live_entries: bool = False
    tr_live_budget_try: float = 10000.0
    tr_live_max_positions: int = 5
    tr_live_min_net_tp_pct: float = 4.0
    tr_live_reserve_pct: float = 2.0
    tr_live_max_single_pct: float = 50.0
    # YEDEK borsa stopu (kullanıcı kararı 2026-10-16): her gerçek TR pozisyonuna botun SL'sinin %buffer altında STOP_LOSS (piyasa)
    # satış emri. Bot önce kendi SL'siyle çıkar ve satmadan önce bu emri iptal eder; bot düşerse borsa korur.
    tr_backup_stop_enabled: bool = True
    tr_backup_stop_buffer_pct: float = 0.3
    nasdaq_fresh_enabled: bool = True   # NASDAQ 15/60 dk RSI/MACD/EMA'yı Alpaca IEX mumlarından taze hesapla (kapalıysa TradingView aynen)
    # Gerçek TR GİRİŞİ maker (onay kutusu 'maker_orders'): en iyi alıştan LIMIT_MAKER, tr_maker_wait_s içinde dolmayan kısım iptal +
    # kalan piyasa emri. Çıkış/stop her zaman piyasa. Emir türü değişikliği = gerçek para: KOD HAZIR, VARSAYILAN KAPALI; admin'in açık
    # teyidiyle TR_MAKER_ENTRY=true yapılır.
    tr_maker_entry: bool = False
    tr_maker_wait_s: float = 20.0
    tr_time_stop_hours: float = 72.0   # gerçek TR pozisyon güvenlik zaman stopu: bu süreyi doldurup tezi işlemeyen pozisyon kapatılır (0 = kapalı)

    # --- Gölge otonom arena (test/öğrenme modu): varlık sınırı yüksek tutulur (örnek zenginliği; kullanıcı kararı 40) ---
    shadow_total_max: int = 40
    shadow_quota_crypto: int = 24
    shadow_quota_nasdaq: int = 24
    shadow_quota_bist: int = 10

    # --- Yönlendirme politikası (TEK YERDEN, açık) ---------------------------------------
    # HYBRID MOD (kullanıcı kararı): Binance TR kriptoları TRADING_MODE=PAPER iken de GERÇEK
    # emirle işlenir (Binance TR'de testnet yok). Bu davranış artık gizli değil, bayrakla açık:
    # False yaparsanız PAPER modda kripto emirleri de simülasyonda kalır.
    crypto_live_override: bool = True
    # True: hisse (Alpaca) emirleri LIVE modda bile paper hesaba gider. Varsayılan False:
    # hisse, TRADING_MODE'u izler (alım, satım, bakiye ve senkron hep aynı hesabı kullanır).
    alpaca_force_paper: bool = False
    # IP beyaz listesi uygulansın mı? (Render/ngrok gibi proxy arkasında kapalı tutun.)
    enforce_ip_allowlist: bool = False

    # --- Piyasa bazlı maliyet / spread / R:R / kota (her piyasa AYRI değerlendirilir) -----
    crypto_round_trip_cost_pct: float = 0.40   # 2 x ~%0.15 komisyon + ~%0.10 kayma
    stock_round_trip_cost_pct: float = 0.10    # komisyonsuz hisse; SEC/FINRA + kayma
    crypto_max_spread_pct: float = 0.30
    stock_max_spread_pct: float = 0.15
    crypto_min_rr: float = 1.5                 # NET (maliyet sonrası) minimum ödül/risk
    stock_min_rr: float = 1.2
    quota_crypto: int = 4                      # Darwin disiplini: eşzamanlı gerçek pozisyon
    quota_nasdaq: int = 4
    quota_bist: int = 2
    quota_total: int = 19                      # TÜM defterler: kâğıt kripto 8 + gerçek Binance TR 5 + NASDAQ 4 + BIST 2 (eskiden 10: 8+5'i engellerdi)
    stock_budget_usd: float = 8000.0           # Alpaca (hisse) yalıtılmış bütçesi
    webhook_max_latency_ms: int = 3000         # Giriş sinyali için azami gecikme (çıkışlarda uygulanmaz)
    
    # Risk Parameters (Esnetilmiş Aktif İşlem Modu)
    max_risk_score_allowed: float = 88.0 # Tavan risk skoru esnetildi
    high_risk_threshold: float = 65.0 # Pozisyon küçültme eşiği yükseltildi
    moderate_risk_threshold: float = 45.0
    
    # Position Sizing (Kullanıcı Talebi: Toplam $2000 Kasa, Maksimum 6 Koin)
    max_capital_per_trade_pct: float = 16.66 # Bütçe 6'ya bölünecek (Her koin için ~%16.6)
    base_portfolio_size: float = 2000.0 # Başlangıç Kasa: $2000 (Binance)
    dynamic_capital_allocation_pct: float = 25.0  # İşlem başına kullanılacak bütçe (%)
    
    # Circuit Breakers & Hard Rules
    flash_crash_volatility_limit: float = 8.0 # Volatilite kilidi %8.0
    volume_anomalies_filter: bool = True  # Hacimsiz sahte kırılım (false breakout) filtresi AKTİF
    volume_anomaly_ratio_threshold: float = 1.2 # Vol.Ratio < 1.2 = BLOK (eski: 0.5)
    macro_event_pause_minutes: int = 5
    max_internal_signal_age_seconds: float = 20.0  # Otonom (webhook-dışı) sinyallerde izin verilen maksimum veri yaşı
    
    # Analyzer Agent Weights
    weight_technical: float = 0.40
    weight_macro: float = 0.35
    weight_sentiment: float = 0.25

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Dynamic Risk Mode
    current_risk_mode: str = Field("NORMAL", alias="CURRENT_RISK_MODE")

    # Risk modu tablosu: (max_risk_score, high_risk_threshold, volume_ratio_min, max_capital_per_trade_pct)
    # TUTARLILIK KURALI: mod ne kadar temkinliyse max_risk ve high_risk_threshold o kadar DÜŞÜK
    # (pozisyon daha erken küçülür / tavan daha erken kapanır), hacim eşiği o kadar YÜKSEK, kasa payı o kadar KÜÇÜK.
    # (Eski tabloda CONSERVATIVE için high_risk_threshold(85) > max_risk(80) idi: küçültme basamağı
    #  hiçbir zaman çalışmıyordu; TIGHT max_risk(90) NORMAL(88)'den daha gevşekti.)
    RISK_MODE_TABLE: ClassVar[Dict[str, Tuple[float, float, float, float]]] = {
        "AGGRESSIVE":   (100.0, 75.0, 1.2, 30.0),
        "NORMAL":       (88.0,  65.0, 1.2, 10.0),
        "SNIPER":       (85.0,  60.0, 1.5, 10.0),
        "TIGHT":        (80.0,  55.0, 1.5, 8.0),
        "CONSERVATIVE": (70.0,  50.0, 2.0, 5.0),
    }

    def _apply_risk_table(self, mode: str):
        key = mode.upper()
        if key not in self.RISK_MODE_TABLE:
            key = "NORMAL"
        (self.max_risk_score_allowed, self.high_risk_threshold,
         self.volume_anomaly_ratio_threshold, self.max_capital_per_trade_pct) = self.RISK_MODE_TABLE[key]
        self.current_risk_mode = key

    def apply_risk_mode(self, mode: str):
        self._apply_risk_table(mode)
        self._persist_risk_mode()

    def set_risk_mode(self, mode: str):
        """Geriye dönük uyumluluk: consecutive_loss_breaker eskiden bu adı çağırıyordu (metot yoktu)."""
        self.apply_risk_mode(mode)

    @property
    def is_paper(self) -> bool:
        """Tek tanım: LIVE dışındaki her mod (PAPER/SIMULATION) paper sayılır.
        (Kodun bir kısmı `== "PAPER"`, bir kısmı `!= "LIVE"` kullanıyordu; SIMULATION modunda
        `== "PAPER"` yanlışlıkla CANLI broker seçiyordu.)"""
        return str(self.trading_mode).upper() != "LIVE"

    @property
    def alpaca_paper(self) -> bool:
        """Alpaca (hisse) için TEK paper/live kararı: alım, satım, bakiye, senkron hep aynı hesabı kullanır."""
        return self.is_paper or bool(self.alpaca_force_paper)

    @property
    def binance_paper(self) -> bool:
        """Binance (kripto) için TEK paper/live kararı.
        Binance TR'de testnet yoktur; crypto_live_override=True iken TR emirleri PAPER modda bile gerçektir."""
        if self.binance_is_tr and self.crypto_live_override:
            return False
        return self.is_paper

    def max_positions_for(self, market: str) -> int:
        """Piyasa başına eşzamanlı gerçek pozisyon kotası (TEK TANIM).
        Eskiden: order_router 4/4/2 (ölü kod), live_stream hisse için 12, RISK_PARAMS 8/4/4, config 6/4 diyordu."""
        m = str(market).upper()
        if m == "CRYPTO":
            if self.is_paper:
                # PAPER modda kripto KÂĞIT defteridir (global Binance varlıkları): kullanıcı kararı eşzamanlı 6 pozisyon.
                # Gerçek TR girişleri ayrı sayılır (tr_live_max_positions) ve bu kotayı tüketmez.
                return max(1, int(self.paper_crypto_max_positions))
            venue = self.binance_tr_max_positions if self.binance_is_tr else self.crypto_max_positions
            return max(1, min(int(venue), int(self.quota_crypto)))
        if m == "BIST":
            return int(self.quota_bist)
        return int(self.quota_nasdaq)

    def paper_for(self, market: str) -> bool:
        return self.binance_paper if str(market).upper() == "CRYPTO" else self.alpaca_paper

    def in_ledger(self, p) -> bool:
        """Pozisyon GEÇERLİ kripto defterinde mi? PAPER modda kota ve bütçe yalnız kâğıt (is_paper=True) pozisyonları sayar;
        gerçek Binance bakiyesi (is_paper=False) kendi hesabında kalır ve kâğıt işlemlerin bütçesini tüketmez.
        Diğer piyasalar her zaman sayılır."""
        if str(getattr(p, "market", "")).upper() != "CRYPTO":
            return True
        return bool(getattr(p, "is_paper", False)) == bool(self.is_paper)

    def _persist_risk_mode(self):
        # Sunucu yeniden baslasa (reload=True) veya sayfa yenilense bile secili
        # Risk & Frekans Modu kaybolmasin diye diske yazilir.
        try:
            with open(RISK_MODE_STATE_FILE, "w", encoding="utf-8") as f:
                json.dump({"current_risk_mode": self.current_risk_mode}, f)
        except Exception:
            pass

    VALID_TRADING_MODES: ClassVar[Tuple[str, ...]] = ("PAPER", "LIVE", "SIMULATION")

    def apply_trading_mode(self, mode: str):
        m = str(mode).upper().strip()
        if m not in self.VALID_TRADING_MODES:
            raise ValueError(f"Geçersiz trading modu: {mode!r}. Geçerli: {self.VALID_TRADING_MODES}")
        self.trading_mode = m
        self._persist_trading_mode()

    def _persist_trading_mode(self):
        try:
            with open(TRADING_MODE_STATE_FILE, "w", encoding="utf-8") as f:
                json.dump({"trading_mode": self.trading_mode}, f)
        except Exception:
            pass

    def load_persisted_trading_mode(self):
        if not os.path.exists(TRADING_MODE_STATE_FILE):
            return
        try:
            with open(TRADING_MODE_STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            saved_mode = data.get("trading_mode")
            if saved_mode and saved_mode.upper() in self.VALID_TRADING_MODES:
                self.trading_mode = saved_mode.upper()
        except Exception:
            pass

    def load_persisted_risk_mode(self):
        if not os.path.exists(RISK_MODE_STATE_FILE):
            return
        try:
            with open(RISK_MODE_STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            saved_mode = data.get("current_risk_mode")
            if saved_mode:
                self.apply_risk_mode(saved_mode)
        except Exception:
            pass

    @property
    def get_allowed_ips_list(self) -> List[str]:
        return [ip.strip() for ip in self.allowed_ips.split(",")]

    @property
    def get_trusted_proxy_ips_list(self) -> List[str]:
        return [ip.strip() for ip in self.trusted_proxy_ips.split(",") if ip.strip()]

settings = Settings()
# Başlangıçta mod tablosunu uygula (aksi halde varsayılan alan değerleri ile NORMAL tablosu çelişiyordu)
settings._apply_risk_table(settings.current_risk_mode)
settings.load_persisted_risk_mode()
settings.load_persisted_trading_mode()
