"""Telegram: Markdown ayrıştırma hatasında düz metin yeniden gönderimi; parola .env'den (python tests/test_telegram_markdown_fallback.py)"""
import asyncio
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"
os.environ.pop("TELEGRAM_AUTH_PASSWORD", None)

import services.engine.telegram_ai_agent as ag
from telegram.error import BadRequest

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


sent = []


async def fake_orig(self, *args, **kwargs):
    sent.append(kwargs.get("parse_mode"))
    if kwargs.get("parse_mode"):
        raise BadRequest("Can't parse entities: can't find end of the entity starting at byte offset 4025")
    return "gonderildi"


ag._orig_send_message = fake_orig
r = asyncio.run(ag._send_message_plain_fallback(None, chat_id=1, text="*bozuk", parse_mode="Markdown"))
ok("Markdown hatasında düz metin yeniden gönderilir", r == "gonderildi" and sent == ["Markdown", None], sent)


async def other_err(self, *args, **kwargs):
    raise BadRequest("Chat not found")


ag._orig_send_message = other_err
try:
    asyncio.run(ag._send_message_plain_fallback(None, chat_id=1, text="x", parse_mode="Markdown"))
    ok("ilgisiz BadRequest yutulmaz", False)
except BadRequest:
    ok("ilgisiz BadRequest yutulmaz", True)

# Parola: koda gömülü değil, .env yoksa boş (kimse giriş yapamaz)
src = open(os.path.join(ROOT, "services", "engine", "telegram_ai_agent.py"), encoding="utf-8").read()
ok("parola kaynak kodda düz metin değil", "Jeliada" not in src)
ok("parola boşsa eşleşme yok (AUTH_PASSWORD and ...)", "if AUTH_PASSWORD and user_text == AUTH_PASSWORD" in src)

print(f"\n{n} kontrol geçti")
