import sys
import subprocess

def run_vps(cmd_str):
    full_cmd = [
        "gcloud.cmd", "compute", "ssh", "instance-20261003-182635",
        "--zone=europe-west4-a",
        "--project=tolgakodaman",
        "--tunnel-through-iap",
        f"--command={cmd_str}"
    ]
    p = subprocess.run(full_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if sys.stdout.encoding and sys.stdout.encoding.lower() not in ('utf-8', 'utf8'):
        try:
            sys.stdout.reconfigure(encoding='utf-8', errors='replace')
            sys.stderr.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass
    if p.stdout:
        try:
            print(p.stdout)
        except Exception:
            print(p.stdout.encode('ascii', errors='replace').decode('ascii'))
    if p.stderr:
        try:
            print(p.stderr, file=sys.stderr)
        except Exception:
            print(p.stderr.encode('ascii', errors='replace').decode('ascii'), file=sys.stderr)
    return p.returncode

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Kullanim: python tools/vps.py \"<komut>\"")
        print("Ornek:   python tools/vps.py \"pm2 status\"")
        sys.exit(1)
    
    cmd = " ".join(sys.argv[1:])
    sys.exit(run_vps(cmd))
