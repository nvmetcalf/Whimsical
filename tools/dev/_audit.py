"""Throw-away deep audit of ``src`` (symbol resolution + conventions).

Run with ``python tools/dev/_audit.py``; it writes ``logs/_audit_<stamp>.txt``
and prints the path.  Checks per module:

* every ``module.attr`` dotted chain resolves against the live imported module
  (project modules *and* pygame) - this catches renamed or missing symbols;
* duplicate definitions of the same name in the same scope;
* ``settings.get/set("key")`` and ``self.settings.<attr>`` against the live
  :mod:`settings` API;
* placeholder markers (TODO / FIXME / XXX) and undocumented stubs;
* imports that are never used again.
"""
import ast
import importlib
import io
import os
import sys
import time
import traceback

os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)

import pygame  # noqa: E402
import settings as settings_module  # noqa: E402

pygame.init()
pygame.display.set_mode((320, 240))

REPORT = os.path.join(ROOT, "logs", "_audit_%d.txt" % int(time.time()))
NAMES = sorted(os.path.splitext(n)[0] for n in os.listdir(SRC)
               if n.endswith(".py") and not n.startswith("__"))
MODULES = {}
IMPORT_ERRORS = []
for _name in NAMES:
    try:
        MODULES[_name] = importlib.import_module(_name)
    except Exception as _exc:
        IMPORT_ERRORS.append("%s: %s: %s" % (_name, type(_exc).__name__, _exc))
        IMPORT_ERRORS.append("".join(
            traceback.format_exc().splitlines(True)[-8:]))

ROOTS = dict(MODULES)
ROOTS["pygame"] = pygame
SETTING_KEYS = set(getattr(settings_module, "SETTING_KEYS", ()))
GAME_SETTINGS = getattr(settings_module, "GameSettings", None)


def dotted(node):
    """Dotted name of a Name/Attribute chain, or None when not a plain chain."""
    parts = []
    current = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return None
    parts.append(current.id)
    parts.reverse()
    return parts


def resolve(parts):
    """Return None when the dotted path exists on the live modules."""
    obj = ROOTS.get(parts[0])
    if obj is None:
        return "root %r is not a module we imported" % parts[0]
    walked = parts[0]
    for part in parts[1:]:
        if not hasattr(obj, part):
            return "%s has no attribute %r" % (walked, part)
        obj = getattr(obj, part)
        walked = "%s.%s" % (walked, part)
    return None


def import_aliases(tree):
    """Map every local alias of a project/pygame module to its dotted path."""
    aliases = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if alias.asname:
                    aliases[alias.asname] = alias.name
                elif top in ROOTS:
                    aliases[top] = top
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            base = node.module.split(".")[0]
            if base in ROOTS:
                for alias in node.names:
                    if alias.name != "*":
                        aliases[alias.asname or alias.name] = "%s.%s" % (
                            node.module, alias.name)
    return aliases


def bound_names(tree):
    """Names bound anywhere in the module, used to spot shadowing."""
    bound = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            bound.add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                bound.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
    return bound


def param_names(tree):
    """Every function/lambda parameter name in the module."""
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            args = node.args
            for group in (args.posonlyargs, args.args, args.kwonlyargs):
                for arg in group:
                    names.add(arg.arg)
            if args.vararg:
                names.add(args.vararg.arg)
            if args.kwarg:
                names.add(args.kwarg.arg)
    return names


def check_chains(tree, aliases, shadowed):
    """Report dotted chains that do not resolve on the live modules."""
    problems = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute):
            continue
        parts = dotted(node)
        if not parts or len(parts) < 2:
            continue
        head = parts[0]
        if head not in aliases or head in shadowed:
            continue
        chain = aliases[head].split(".") + parts[1:]
        if chain[0] not in ROOTS:
            continue
        if len(chain) > 1 and not hasattr(ROOTS[chain[0]], chain[1]):
            try:  # a submodule may only show up once it has been imported
                importlib.import_module(".".join(chain[:2]))
                ROOTS[chain[0]] = importlib.import_module(chain[0])
            except Exception:
                pass
        reason = resolve(chain)
        if reason:
            problems.append((node.lineno, "symbol: %s (%s)" % (
                ".".join(chain), reason)))
    return problems


def check_duplicates(tree):
    """Report a name defined twice in the same scope (a bad merge tell)."""
    problems = []
    seen = {}

    def is_property_leg(node):
        """True when a definition is one leg of a ``@property`` stack."""
        for item in getattr(node, "decorator_list", []):
            text = ast.unparse(item)
            if text == "property" or text.startswith(
                    (node.name + ".setter", node.name + ".deleter",
                     node.name + ".getter")):
                return True
        return False

    def report(scope, kind, node):
        key = (scope, kind, node.name)
        if key in seen:
            first_line, first_node = seen[key]
            if is_property_leg(node) or is_property_leg(first_node):
                # ``@property`` plus ``@name.setter`` defines one name twice on
                # purpose, which is not the accidental overwrite we hunt for.
                return
            problems.append((node.lineno, "duplicate %s %r (first at line %d)"
                             % (kind, node.name, first_line)))
        else:
            seen[key] = (node.lineno, node)

    def walk(body, cls, func):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                report(cls or func, "method" if cls else "def", node)
                walk(node.body, cls, ("%s/%s" % (func, node.name))
                     if func else node.name)
            elif isinstance(node, ast.ClassDef):
                report(cls, "class", node)
                walk(node.body, ("%s/%s" % (cls, node.name)) if cls
                     else node.name, "")
            elif isinstance(node, ast.Try):
                inner = list(node.body) + list(node.orelse or []) + list(
                    node.finalbody or [])
                for handler in node.handlers:
                    inner.extend(handler.body)
                walk(inner, cls, func)
            elif isinstance(node, (ast.If, ast.With, ast.AsyncWith, ast.For,
                                   ast.AsyncFor, ast.While)):
                inner = (list(node.body)
                         + list(getattr(node, "orelse", None) or []))
                walk(inner, cls, func)

    walk(tree.body, "", "")
    return problems


def check_settings(tree):
    """Report settings keys and GameSettings attributes that do not exist."""
    problems = []
    if not SETTING_KEYS:
        return [(1, "settings.SETTING_KEYS could not be read")]
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and node.args and isinstance(
                node.func, ast.Attribute):
            owner = node.func.value
            owner_name = (owner.id if isinstance(owner, ast.Name) else
                          owner.attr if isinstance(owner, ast.Attribute) else None)
            if owner_name in ("settings", "store", "settings_obj") and \
                    node.func.attr in ("get", "set", "setdefault"):
                key = node.args[0]
                if isinstance(key, ast.Constant) and isinstance(key.value, str) \
                        and key.value not in SETTING_KEYS:
                    problems.append((node.lineno, "settings key %r is not a "
                                     "known setting" % key.value))
        elif isinstance(node, ast.Attribute) and GAME_SETTINGS is not None:
            owner = node.value
            if isinstance(owner, ast.Attribute) and owner.attr == "settings" \
                    and isinstance(owner.value, ast.Name) \
                    and owner.value.id == "self" and not node.attr.startswith("_"):
                attr = node.attr
                if not hasattr(GAME_SETTINGS, attr) and attr not in SETTING_KEYS:
                    problems.append((node.lineno,
                                     "GameSettings has no attribute %r" % attr))
    return problems


def check_placeholders(lines):
    """Report leftover development markers."""
    problems = []
    for index, line in enumerate(lines, start=1):
        stripped = line.strip()
        for marker in ("TODO", "FIXME", "XXX"):
            if marker in stripped:
                problems.append((index, "marker: %s" % stripped[:72]))
    return problems


def check_stubs(tree):
    """
    Flag ``raise NotImplementedError`` bodies that document nothing.

    A documented ``raise NotImplementedError`` is the conventional way for a
    base class to declare a hook its subclasses must fill in, which is design
    rather than a leftover.  An undocumented one is usually work that never
    happened, so only that second case is reported.

    @param tree: Parsed module to inspect
    @returns List of ``(line number, message)`` tuples
    """
    problems = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if ast.get_docstring(node):
            continue
        for statement in node.body:
            if (isinstance(statement, ast.Raise)
                    and isinstance(statement.exc, ast.Call)
                    and getattr(statement.exc.func, "id", "")
                    == "NotImplementedError"):
                problems.append((statement.lineno, "stub %s() raises "
                                 "NotImplementedError without a docstring"
                                 % node.name))
    return problems


def check_unused_imports(tree, lines):
    """Report imports whose name never appears again in the file."""
    imported = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported[alias.asname or alias.name.split(".")[0]] = node.lineno
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name != "*":
                    imported[alias.asname or alias.name] = node.lineno
    body = "\n".join(line for line in lines
                     if not line.strip().startswith(("import ", "from ")))
    problems = []
    for alias, lineno in sorted(imported.items(), key=lambda item: item[1]):
        line = lines[lineno - 1] if lineno <= len(lines) else ""
        if "noqa" in line:
            continue
        if body.count(alias) == 0:
            problems.append((lineno, "unused import %r" % alias))
    return problems


out = io.open(REPORT, "w", encoding="utf-8")


def log(*parts):
    out.write(" ".join(str(p) for p in parts) + "\n")


if IMPORT_ERRORS:
    log("===== IMPORT ERRORS =====")
    for line in IMPORT_ERRORS:
        log(line.rstrip())

for name in NAMES:
    path = os.path.join(SRC, name + ".py")
    with io.open(path, encoding="utf-8") as handle:
        source = handle.read()
    lines = source.splitlines()
    try:
        tree = ast.parse(source, path)
    except SyntaxError as exc:
        log("\n===== %s.py =====\n  SYNTAX ERROR: %s (line %s)" % (
            name, exc.msg, exc.lineno))
        continue
    aliases = import_aliases(tree)
    shadowed = bound_names(tree) | param_names(tree)
    problems = []
    problems += check_chains(tree, aliases, shadowed)
    problems += check_duplicates(tree)
    problems += check_settings(tree)
    problems += check_placeholders(lines)
    problems += check_stubs(tree)
    problems += check_unused_imports(tree, lines)
    log("\n===== %s.py (%d lines, %d alias(es)) =====" % (
        name, len(lines), len(aliases)))
    if not problems:
        log("  clean")
    for lineno, message in sorted(set(problems)):
        log("  line %-5d %s" % (lineno, message))

out.close()
print(REPORT)
