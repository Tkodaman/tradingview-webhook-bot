"""prompt.txt dosyasını LLM zincirine (Claude anahtar havuzu -> Gemini) gönderip yanıtı yazdırır.
Kullanım: python tools/claude_analyze.py   (prompt.txt çalışma dizininde). Anahtarlar yalnız .env'den (CLAUDE_API_KEY / CLAUDE_API_KEYS / GEMINI_API_KEY)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main() -> int:
    from dotenv import load_dotenv
    load_dotenv()
    try:
        with open("prompt.txt", "r", encoding="utf-8") as f:
            prompt_text = f.read()
    except Exception as e:
        print(f"HATA: prompt.txt okunamadi: {e}")
        return 1
    try:
        from services.ai.llm_gateway import llm_chat
        print(llm_chat([{"role": "user", "content": prompt_text}], 4096))
        return 0
    except Exception as e:
        print(f"LLM zinciri hatasi: {e}")
        return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
