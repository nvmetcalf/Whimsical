"""Run every smoke test and boot path, writing one combined report.

Run with ``python tools/dev/_run_all.py``; it prints the report path.  Each job
runs in its own process with the dummy SDL drivers so nothing needs a window,
a keyboard, or a sound device.
"""
import io
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REPORT = os.path.join(ROOT, "logs", "_tests_%d.txt" % int(time.time()))
ENV = dict(os.environ,
           SDL_AUDIODRIVER="dummy", SDL_VIDEODRIVER="dummy",
           PYTHONIOENCODING="utf-8", PYTHONUTF8="1",
           PYTHONDONTWRITEBYTECODE="1")

JOBS = [
    ("smoke_sprites", ["tools/smoke_sprites.py"], 300),
    ("smoke_forest", ["tools/smoke_forest.py"], 600),
    ("smoke_creature", ["tools/smoke_creature.py"], 900),
    ("smoke_player", ["tools/smoke_player.py"], 900),
    ("legs check", ["tools/dev/_legs_check.py"], 300),
    ("landing check", ["tools/dev/_landing_check.py"], 900),
    ("river width check", ["tools/dev/_riverwidth_check.py"], 900),
    ("bridge end check", ["tools/dev/_bridge_end_check.py"], 900),
    ("deck walk check", ["tools/dev/_deck_walk_check.py"], 900),
    ("walled-in check", ["tools/dev/_walled_in_check.py"], 900),
    ("stranded check", ["tools/dev/_stranded_check.py"], 900),
    ("music check", ["tools/dev/_music_check.py"], 300),
    ("key check", ["tools/dev/_keycheck.py"], 300),
    ("lasso/weather check", ["tools/dev/_lasso_weather_check.py"], 900),
    ("reach check", ["tools/dev/_reachcheck.py"], 900),
    ("departure check", ["tools/dev/_departure_check.py"], 900),
    ("floor check", ["tools/dev/_floor_check.py"], 600),
    ("roster fit check", ["tools/dev/_rosterfit_check.py"], 300),
    ("footprint check", ["tools/dev/_footprint_check.py"], 300),
    ("smoke_app", ["tools/smoke_app.py"], 900),
    ("generate_audio (verify)", ["tools/generate_audio.py"], 900),
    ("module boot", ["-m", "src.main", "--auto-start", "--frames", "3",
                     "--seed", "42", "--no-audio", "--log-level", "WARNING"], 300),
    ("launcher boot", ["main.py", "--auto-start", "--frames", "2", "--seed", "7",
                       "--no-audio", "--log-level", "WARNING"], 300),
    ("help", ["-m", "src.main", "--help"], 120),
]


def tail(text, count=45):
    lines = (text or "").splitlines()
    if len(lines) <= count:
        return text or ""
    return "\n".join(lines[:count // 3] + ["   ... %d line(s) skipped ..."
                                           % (len(lines) - count)]
                     + lines[-count // 3 * 2:])


out = io.open(REPORT, "w", encoding="utf-8")
failures = []
for name, args, limit in JOBS:
    command = [sys.executable, "-X", "utf8"] + args
    started = time.time()
    try:
        proc = subprocess.run(command, cwd=ROOT, env=ENV,
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=limit)
        code, stdout, stderr = proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as exc:
        code, stdout, stderr = "timeout", exc.stdout or "", exc.stderr or ""
    elapsed = time.time() - started
    status = "OK  " if code == 0 else "FAIL"
    if code != 0:
        failures.append("%s (exit %s)" % (name, code))
    out.write("\n===== %s %s  [%s]  %.1fs =====\n$ %s\n" % (
        status, name, code, elapsed, " ".join(args)))
    if (stdout or "").strip():
        out.write("--- stdout ---\n%s\n" % tail(stdout))
    if (stderr or "").strip():
        out.write("--- stderr ---\n%s\n" % tail(stderr))
    out.flush()
    print("%s %-24s exit=%s (%.1fs)" % (status, name, code, elapsed))

out.write("\n===== SUMMARY =====\n")
if failures:
    out.write("FAILED: %s\n" % "; ".join(failures))
else:
    out.write("all jobs passed\n")
out.close()
# Echo the verdict as well as the path, so a single run is enough to see it.
print("all jobs passed" if not failures
      else "FAILED: %s" % "; ".join(failures))
print(REPORT)
sys.exit(1 if failures else 0)
