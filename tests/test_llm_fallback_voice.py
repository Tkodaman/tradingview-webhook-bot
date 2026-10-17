"""LLM zinciri (Claude -> Gemini) + Voice Engine ayrıştırma testleri (düz assert): python tests/test_llm_fallback_voice.py"""
import asyncio, logging, os, sys, types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
os.environ["USE_POSTGRES"] = "false"
for k in ("CLAUDE_API_KEY", "CLAUDE_API_KEYS", "ANTHROPIC_AUTH_TOKEN", "GEMINI_API_KEY", "GEMINI_API_KEY_1", "GEMINI_API_KEYS"):
    os.environ[k] = ""

from services.ai import llm_master_agent as LM
from services.ai import claude_agent as CA


class FakeClaude:
    def __init__(self, ready=True, reply='{"alarm":"a","thought":"t"}'):
        self.ready, self.reply, self.calls = ready, reply, []
    def is_ready(self): return self.ready
    def chat(self, user_message, system_prompt=None, max_tokens=1024):
        self.calls.append(user_message)
        return self.reply


def test_every_call_goes_through_the_chain_and_keeps_offline_markers():
    a = LM.LLMMasterAgentService()
    fc = FakeClaude(); CA.claude_agent = fc
    assert a.chat("x", engine_preference="astra").startswith("{") and fc.calls == ["x"], "eski engine_preference kabul edilir, etkisizdir"
    CA.claude_agent = FakeClaude(reply="[CLAUDE_ERROR] tüm anahtarlar beklemede")
    assert a.chat("x") == "[LLM_OFFLINE]", "hata yanıtı içerik sayılmaz; eski çağıranlar bu işarete bakar"
    CA.claude_agent = FakeClaude(reply="[CLAUDE_OFFLINE]")
    assert a.chat("x") == "[LLM_OFFLINE]"
    class Boom(FakeClaude):
        def chat(self, *a, **k): raise RuntimeError("ağ")
    CA.claude_agent = Boom()
    assert a.chat("x") == "[LLM_OFFLINE]", "zincir istisnası çağırana sızmaz"


def test_analyze_signal_now_uses_the_chain_and_survives_bad_json():
    a = LM.LLMMasterAgentService()
    CA.claude_agent = FakeClaude(reply='önsöz {"action":"BUY","confidence":71,"risk_level":"LOW"} sonsöz')
    r = a.analyze_signal("BTCUSDT", {"rsi": 55})
    assert r["action"] == "BUY" and r["confidence"] == 71
    CA.claude_agent = FakeClaude(reply="[CLAUDE_ERROR] x")
    assert a.analyze_signal("BTCUSDT", {})["action"] == "WAIT", "zincir yoksa güvenli varsayılan: WAIT"


def test_no_astra_or_openai_left():
    import services.ai.llm_gateway as GW
    assert not hasattr(GW, "astra_chat") and not hasattr(GW, "astra_credentials")
    for f in ("services/ai/llm_master_agent.py", "services/ai/llm_gateway.py", "services/ai/claude_agent.py", "routers/copilot_router.py",
              "routers/ai_chat_router.py", "services/ai_agent/research_engine.py", "services/engine/voice_engine.py"):
        src = open(os.path.join(ROOT, f), encoding="utf-8").read()
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
        assert "from openai" not in code and "import openai" not in code and "OPENAI_API_KEY" not in code and "ASTRA_API_KEY" not in code, f


def test_voice_engine_offline_is_quiet_and_json_is_extracted():
    from services.engine import voice_engine as VE
    logs = []
    VE.logger = types.SimpleNamespace(info=lambda m: logs.append(("i", m)), warning=lambda m: logs.append(("w", m)),
                                      error=lambda m: logs.append(("e", m)))
    v = VE.AIVoiceEngine()
    from services.ai import llm_master_agent as mod
    from services.engine import opportunity_pipeline as OP
    calls = []
    mod.llm_master_agent.chat = lambda *a, **k: calls.append(a) or "[LLM_OFFLINE]"
    OP.opportunity_pipeline.snapshot = {"ts": 0.0, "items": [], "counts": {}}
    asyncio.run(v.generate_voice())
    assert not calls, "hatta alıma yakın varlık yoksa LLM çağrılmaz (sıfır veriden yorum üretilmez)"
    import time as _t
    OP.opportunity_pipeline.snapshot = {"ts": _t.time(), "counts": {}, "items": [
        {"symbol": "SOLUSDT", "stage": "RAMAK KALA", "proximity": 88, "runway": 5.2, "confidence": 61.0, "change_pct": 1.2,
         "missing": ["sırada tutunma (kalıcılık) bekleniyor"], "missing_keys": ["hazır"]}]}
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
