"""
LLM ANA AJANI — tek giriş noktası. Zincir: Claude (darkapi, çok anahtarlı havuz) -> Gemini (Pro -> Flash).
Astra-6/OpenAI vekili ve eski Gemini SDK istemcisi kaldırıldı (17 Eki 2026): her çağrı services/ai/claude_agent.py üzerinden geçer,
o da tüm Claude anahtarları bekleme/hata durumundaysa services/ai/llm_gateway.gemini_chat'e düşer.
Dönüş sözleşmesi (eski çağıranlar bu işaretlere bakar): yanıt metni | '[LLM_OFFLINE]' (hiçbir sağlayıcı yok/yanıt vermedi).
"""
import re
import json
from core.logger import logger


class LLMMasterAgentService:
    def __init__(self):
        self._last_error = ''

    def _agent(self):
        from services.ai.claude_agent import claude_agent
        return claude_agent

    @property
    def _ready(self):
        try:
            from services.ai.llm_gateway import gemini_keys
            return bool(self._agent().is_ready() or gemini_keys())
        except Exception:
            return False

    def chat(self, user_message, system_prompt=None, max_tokens=1024, engine_preference=None):
        """engine_preference yalnız eski çağıranlarla uyumluluk için kabul edilir (artık etkisi yok: tek zincir)."""
        try:
            out = self._agent().chat(user_message=user_message, system_prompt=system_prompt, max_tokens=max_tokens)
        except Exception as e:
            self._last_error = f'{type(e).__name__}: {e}'[:160]
            logger.warning(f'[LLM AGENT] zincir hatası: {self._last_error}')
            return '[LLM_OFFLINE]'
        if not out or str(out).startswith('['):          # '[CLAUDE_OFFLINE]' / '[CLAUDE_ERROR] ...' -> eski işarete çevir
            self._last_error = str(out)[:160]
            return '[LLM_OFFLINE]'
        return out

    def analyze_signal(self, symbol, indicators, regime='UNKNOWN', score=0.0):
        try:
            from services.engine.experience_memory_engine import experience_memory_engine
            past_trades = [t for t in experience_memory_engine.trade_history if t.symbol == symbol]
            past_context = f"Önceki İşlem Sayısı: {len(past_trades)}. "
            if past_trades:
                win_rate = sum(1 for t in past_trades if t.is_win) / len(past_trades) * 100
                past_context += f"Win Rate: %{win_rate:.1f}. "
        except Exception:
            past_context = "Geçmiş işlem verisi yok."

        rsi    = indicators.get('rsi', 'N/A')
        macd   = indicators.get('macd', 'N/A')
        vol    = indicators.get('volume_ratio', 'N/A')
        adx    = indicators.get('adx', 'N/A')
        cmf    = indicators.get('cmf', 'N/A')
        ema_gc = indicators.get('ema_golden_cross', 'N/A')
        atr    = indicators.get('atr_pct', 'N/A')
        chg    = indicators.get('change_pct', 'N/A')
        
        prompt = (
            'Sen Yüce Divan Baş Yargıcısın (Tier-1 Finansal Yapay Zeka). '
            'Aşağıdaki varlık için KARAR vermeden önce kendi içinde bir MÜNAZARA (Debate) yapacaksın.\n'
            'Adım 1: BOĞA (Alıcı) tarafının argümanlarını düşün (Neden alınmalı?).\n'
            'Adım 2: AYI (Satıcı) tarafının argümanlarını düşün (Neden tuzak olabilir, riskler neler?).\n'
            'Adım 3: Geçmiş Hafıza (RAG Context) ile bu argümanları sentezle.\n'
            'Adım 4: Yalnızca JSON formatında nihai kararını ver.\n\n'
            f'Sembol: {symbol} | Rejim: {regime} | Teknik Skor: {score}\n'
            f'Geçmiş Hafıza (RAG): {past_context}\n'
            f'Teknikler -> RSI:{rsi} MACD:{macd} Vol:{vol} ADX:{adx} CMF:{cmf} EMA_GC:{ema_gc} ATR%:{atr} Chg%:{chg}\n\n'
            'DÖNDÜRMEN GEREKEN FORMAT SADECE JSON:\n'
            '{"bull_case":"...", "bear_case":"...", "action":"BUY|SELL|WAIT", "confidence":0-100, "reasoning":"...", "tp_suggestion":"3.0", "sl_suggestion":"1.5", "risk_level":"LOW|MEDIUM|HIGH"}'
        )
        raw = self.chat(user_message=prompt, system_prompt='Sen Tier-1 kalibresinde bir finansal analistsin. Sadece JSON dön.', max_tokens=512)
        try:
            match = re.search(r'\{.*\}', raw, re.DOTALL)
            if match:
                return json.loads(match.group())
        except Exception as e:
            logger.error(f"[DEBATE ERROR] LLM JSON ayıklanamadı: {e}")
        
        return {'bull_case': '', 'bear_case': '', 'action': 'WAIT', 'confidence': 50, 'reasoning': 'parse hatasi', 'tp_suggestion': '3.0', 'sl_suggestion': '1.5', 'risk_level': 'MEDIUM'}

    def market_commentary(self, symbols_data):
        lines = [str(s.get('symbol')) + ':' + str(s.get('decision','?')) + ' RSI:' + str(s.get('rsi',0)) for s in symbols_data[:8]]
        prompt = 'Asagidaki piyasa verilerine bakarak 3 cumlelik Turkce piyasa yorumu yaz:\n' + '\n'.join(lines)
        return self.chat(user_message=prompt, max_tokens=300)

    def strategy_advisor(self, trade_history, current_mode):
        wins = [t for t in trade_history if t.get('net_pnl', 0) > 0]
        total_pnl = sum(t.get('net_pnl', 0) for t in trade_history)
        win_rate = (len(wins) / len(trade_history) * 100) if trade_history else 0
        prompt = ('Trading performans: ' + str(len(trade_history)) + ' islem, Win%' + str(round(win_rate,1)) +
                  ', PnL$' + str(round(total_pnl,2)) + ', Mod:' + current_mode +
                  '\nTurkce: 1) Performans 2) Onerilen mod (SNIPER/AGGRESSIVE/NORMAL/TIGHT/CONSERVATIVE) 3) Neden')
        return self.chat(user_message=prompt, max_tokens=256)

    def is_ready(self):
        return self._ready

    def status(self):
        try:
            from services.ai.llm_gateway import gemini_status
            g = gemini_status()
        except Exception:
            g = {}
        c = {}
        try:
            c = self._agent().status()
        except Exception:
            pass
        return {'ready': self._ready, 'chain': 'claude -> gemini', 'claude': c, 'gemini': g, 'last_error': self._last_error}

llm_master_agent = LLMMasterAgentService()
