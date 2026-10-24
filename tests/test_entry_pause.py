"""Seçim durdurma bayrağı: bayrak varken yeni otonom girişler durur; bayrak yoksa normal (python tests/test_entry_pause.py)"""
import os, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"

from services.engine import autonomous_loop as AL

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


tmp = tempfile.mkdtemp()
AL.ENTRY_PAUSE_FLAG = os.path.join(tmp, "entry_pause.flag")
ok("bayrak yokken girişler açık", not AL.entries_paused())
open(AL.ENTRY_PAUSE_FLAG, "w").close()
ok("bayrak varken girişler durur", AL.entries_paused())
os.remove(AL.ENTRY_PAUSE_FLAG)
ok("bayrak silinince girişler geri açılır", not AL.entries_paused())
print(f"\n{n} kontrol geçti.")
