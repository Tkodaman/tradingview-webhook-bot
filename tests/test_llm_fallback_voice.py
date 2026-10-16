"""LLM Claude yedeği + Voice Engine ayrıştırma testleri (düz assert): python tests/test_llm_fallback_voice.py"""
import asyncio, logging, os, sys, types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
os.environ["USE_POSTGRES"] = "false"
for k in ("OPENAI_API_KEY", "GEMINI_API_KEY"):
    os.environ[k] = ""

from services.ai import llm_master_agent as LM
from services.ai import claude_agent as CA


class FakeClaude:
    def __init__(self, ready=True, reply='{"alarm":"a","thought":"t"}'):
        self.ready, self.reply, self.calls = ready, reply, 0
    def is_ready(self): return self.ready
    def chat(self, user_message, system_prompt=None, max_tokens=1024):
        self.calls += 1
        return self.reply


def test_offline_without_opt_in_never_calls_claude():
    """Karar akışına yakın çağıranlar (varsayılan) davranışı değişmez: '[LLM_OFFLINE]'."""
    a = LM.LLMMasterAgentService()
    fc = FakeClaude(); CA.claude_agent = fc
    assert a.chat("x") == "[LLM_OFFLINE]" and fc.calls == 0
    assert a.analyze_signal("BTCUSDT", {}) is not None and fc.calls == 0, "analyze_signal Claude'a gitmez"


def test_opt_in_falls_back_to_claude_and_ignores_error_replies():
    a = LM.LLMMasterAgentService()
    CA.claude_agent = FakeClaude()
    assert a.chat("x", allow_claude=True).startswith("{")
    CA.claude_agent = FakeClaude(reply="[CLAUDE_ERROR] 429")
    assert a.chat("x", allow_claude=True) == "[LLM_OFFLINE]", "hata yanıtı içerik sayılmaz"
    CA.claude_agent = FakeClaude(ready=False)
    assert a.chat("x", allow_claude=True) == "[LLM_OFFLINE]"


def test_voice_engine_offline_is_quiet_and_json_is_extracted():
    from services.engine import voice_engine as VE
    logs = []
    VE.logger = types.SimpleNamespace(info=lambda m: logs.append(("i", m)), warning=lambda m: logs.append(("w", m)),
                                      error=lambda m: logs.append(("e", m)))
    v = VE.AIVoiceEngine()
    VE.llm_master_agent = None
    from services.ai import llm_master_agent as mod
    seq = iter(["[LLM_OFFLINE]", "[LLM_OFFLINE]", 'Tabii!\n```json\n{"alarm":"A","thought":"T"}\n```', 'önsöz {"alarm":"B","thought":"U"} sonsöz'])
    mod.llm_master_agent.chat = lambda *a, **k: next(seq)
    for _ in range(2):
        asyncio.run(v.generate_voice())
    errs = [m for t, m in logs if t == "e" and "parse" in m]
    warns = [m for t, m in logs if t == "w" and "LLM yanıt vermedi" in m]
    assert not errs and len(warns) == 1, (errs, warns)      # saatte bir uyarı, parse hatası YOK
    asyncio.run(v.generate_voice())
    assert v.current_alarm == "A"
    asyncio.run(v.generate_voice())
    assert v.current_alarm == "B", "JSON çevresindeki metin ayıklanır"


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f(); print("OK", f.__name__)
    print(f"{len(fns)} test geçti")
