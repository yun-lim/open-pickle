import subprocess, sys
for f in ("stream", "change", "upward", "handle"):
    print("=====", f, flush=True); subprocess.run([sys.executable, f"emu/{f}.py", sys.argv[1]], timeout=900)
