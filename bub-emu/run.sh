#!/usr/bin/env bash
cd "$(dirname "$0")/.."
adb wait-for-device; adb shell settings put secure show_ime_with_hard_keyboard 1; sleep 20
d=bub-emu/out; mkdir -p $d
adb install -r bub-emu/app.apk; adb logcat -c
timeout 1200 python3 bub-emu/bubble.py emulator-5554 $d 2>&1 | tee $d/run.log
adb exec-out screencap -p > $d/99-last.png
adb logcat -d -b crash > $d/crash.txt
python3 - <<'E'
import json, subprocess, pathlib
d = pathlib.Path("bub-emu/out/slow"); t = json.loads((d / "times.json").read_text())
for i, _ in enumerate(t["times"]):
    raw = (d / f"{i:04d}.raw").read_bytes(); w, h = (int.from_bytes(raw[k:k + 4], "little") for k in (0, 4))
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pixel_format", "rgba", "-video_size", f"{w}x{h}", "-i", "-", "-vf", "scale=540:-1:flags=lanczos", str(d / f"{i:04d}.png")], input=raw[len(raw) - w * h * 4:], check=True)
    (d / f"{i:04d}.raw").unlink()
E
adb uninstall com.openpickle.app; adb install -r bub-emu/app.apk
mkdir -p $d/smoke; timeout 600 python3 android/chat_ui_smoke.py emulator-5554 $d/smoke 2>&1 | tee $d/smoke/run.log
true
