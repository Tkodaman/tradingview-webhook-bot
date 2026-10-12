import json
import os

p = "data/shadow_history_archive.json"
if os.path.exists(p):
    with open(p, "r", encoding="utf-8") as f:
        data = json.load(f)
    cleaned = [d for d in data if "TESTUSDT" not in d.get("symbol", "")]
    with open(p, "w", encoding="utf-8") as f:
        json.dump(cleaned, f, indent=2)
    print("Cleaned test trades from archive.")
