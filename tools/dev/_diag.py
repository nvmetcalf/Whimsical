"""Throw-away diagnostic pass: inventory, compile, import, quick probes."""
import compileall
import io
import os
import sys
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(ROOT, "logs", "_diag.txt")
SKIP_DIRS = {"__pycache__", ".git", ".venv", "venv", "node_modules", ".idea"}

os.chdir(ROOT)
out = io.open(OUT, "w", encoding="utf-8")


def log(*parts):
    out.write(" ".join(str(p) for p in parts) + "\n")


def section(title):
    log("\n===== %s =====" % title)


section("INVENTORY")
for dirpath, dirnames, filenames in os.walk("."):
    dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
    rel = os.path.relpath(dirpath, ".").replace("\\", "/")
    depth = 0 if rel == "." else rel.count("/") + 1
    if depth > 2:
        dirnames[:] = []
        continue
    log("DIR %s" % rel)
    for name in sorted(filenames):
        path = os.path.join(dirpath, name)
        try:
            size = os.path.getsize(path)
        except OSError:
            size = -1
        log("   %9d  %s" % (size, os.path.relpath(path, ".").replace("\\", "/")))

section("COMPILE (all .py outside logs/)")
targets = []
for dirpath, dirnames, filenames in os.walk("."):
    dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and d != "logs")
    for name in sorted(filenames):
        if name.endswith(".py"):
            targets.append(os.path.join(dirpath, name))
for path in sorted(targets):
    with io.open(path, "rb") as handle:
        raw = handle.read()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff") or raw[:3] == b"\xef\xbb\xbf":
        log("ENCODING %s starts with a byte-order mark %r" % (path, raw[:4]))
    try:
        source = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        log("ENCODING %s is not valid UTF-8: %s" % (path, exc))
        source = raw.decode("utf-8", "replace")
    try:
        compile(source, path, "exec")
    except SyntaxError as exc:
        log("SYNTAX %s: %s (line %s)" % (path, exc.msg, exc.lineno))
log("compiled %d file(s)" % len(targets))

section("IMPORTS (src)")
sys.path.insert(0, os.path.join(ROOT, "src"))
import pygame  # noqa: E402
pygame.init()
pygame.display.set_mode((320, 240))
names = sorted(
    os.path.splitext(n)[0] for n in os.listdir(os.path.join(ROOT, "src"))
    if n.endswith(".py") and not n.startswith("__"))
for name in names:
    try:
        __import__(name)
        log("ok       %s" % name)
    except Exception as exc:
        log("IMPORTFAIL %s: %s: %s" % (name, type(exc).__name__, exc))
        log("".join(traceback.format_exc().splitlines(True)[-6:]))

section("MODULE AUDIT (src)")
for name in names:
    try:
        module = __import__(name)
    except Exception:
        continue
    public = [a for a in dir(module) if not a.startswith("_")]
    log("%-28s %s" % (name, ", ".join(public[:26])))

section("TOOLS")
tools_dir = os.path.join(ROOT, "tools")
for name in sorted(os.listdir(tools_dir)):
    path = os.path.join(tools_dir, name)
    if os.path.isfile(path) and name.endswith(".py"):
        with io.open(path, "rb") as handle:
            raw = handle.read()
        text = raw.decode("utf-8", "replace")
        imports = [line.strip() for line in text.splitlines()
                   if line.strip().startswith(("import ", "from "))]
        log("%-26s %6d bytes  imports: %s" % (
            name, len(text), "; ".join(imports[:8])))

section("ASSETS")
assets = os.path.join(ROOT, "assets")
for dirpath, dirnames, filenames in os.walk(assets):
    rel = os.path.relpath(dirpath, ROOT).replace("\\", "/")
    log("%s: %d file(s)" % (rel, len(filenames)))
    for name in sorted(filenames):
        log("   %9d  %s" % (os.path.getsize(os.path.join(dirpath, name)), name))

out.close()
print("wrote", OUT)
