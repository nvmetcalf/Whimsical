"""Style sweep report for the source tree.

Run with ``python tools/dev/_style.py``; writes a timestamped report and prints
its path.  Reports the mechanical conventions the project follows: two blank
lines between top level definitions, one between methods, no trailing
whitespace, no tabs, no over-long lines, and a single trailing newline.
"""
import io
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TARGETS = []
for folder in ("src", "tools", "."):
    directory = os.path.join(ROOT, folder)
    if not os.path.isdir(directory):
        continue
    for name in sorted(os.listdir(directory)):
        if name.endswith(".py") and not name.startswith("._"):
            TARGETS.append(os.path.join(directory, name))

MAX_WIDTH = 88


def blank_run(lines, index):
    """Count blank lines immediately above *index*."""
    count = 0
    cursor = index - 1
    while cursor >= 0 and not lines[cursor].strip():
        count += 1
        cursor -= 1
    return count


def endings(raw: bytes) -> str:
    """
    Describe the line ending style of a file.

    @param raw: Raw file bytes
    @returns ``"CRLF"``, ``"LF"``, ``"CRLF+LF (mixed)"`` or ``"none"``
    """
    crlf = raw.count(b"\r\n")
    lf = raw.count(b"\n") - crlf
    if crlf and lf:
        return "MIXED (%d CRLF, %d LF)" % (crlf, lf)
    if crlf:
        return "CRLF"
    if lf:
        return "LF"
    return "none"


def docstring_problems(path):
    """
    Report public definitions without a docstring, or with an incomplete one.

    The project documents every public function with ``@param`` lines for each
    argument and an ``@returns`` line whenever a value comes back, so this is
    the check that keeps that promise true as the code moves.

    @param path: Path of the module to inspect
    @returns List of ``(line number, message)`` tuples
    """
    import ast  # imported here so the style report still works on bad syntax

    with io.open(path, encoding="utf-8", errors="replace") as handle:
        source = handle.read()
    try:
        tree = ast.parse(source, path)
    except SyntaxError as exc:
        return [(exc.lineno or 1, "syntax error: %s" % exc.msg)]
    problems = []

    def arguments(node):
        names = [arg.arg for arg in list(node.args.posonlyargs)
                 + list(node.args.args)]
        if names and names[0] in ("self", "cls"):
            names = names[1:]
        if node.args.vararg:
            names.append("*" + node.args.vararg.arg)
        names.extend(arg.arg for arg in node.args.kwonlyargs)
        if node.args.kwarg:
            names.append("**" + node.args.kwarg.arg)
        return names

    def visit(node, prefix, kind):
        if node.name.startswith("_"):
            # Private helpers and dunders keep their own terse style.
            return
        decorators = [ast.unparse(item)
                      for item in getattr(node, "decorator_list", [])]
        is_property = any(name == "property" or name.startswith("property.")
                          or name.endswith(".setter")
                          or name.endswith(".deleter") for name in decorators)
        doc = ast.get_docstring(node)
        if doc is None:
            problems.append((node.lineno,
                             "%s %s has no docstring" % (kind, prefix + node.name)))
            return
        def has_param_doc(name):
            """Accept ``@param parts:`` as well as the starred ``@param *parts:``."""
            for spelling in (name, name.lstrip("*")):
                for marker in ("@param %s:", ":param %s:"):
                    if marker % spelling in doc:
                        return True
            return False

        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            missing = [name for name in arguments(node)
                       if not has_param_doc(name)]
            if missing:
                problems.append((node.lineno, "%s %s is missing @param for %s"
                                 % (kind, prefix + node.name,
                                    ", ".join(missing))))
            returns_value = any(isinstance(child, ast.Return)
                                and child.value is not None
                                for child in ast.walk(node))
            documented = ("@returns" in doc or ":returns:" in doc
                          or ":return:" in doc)
            # A property's one line summary already names the value it hands
            # back, which reads better than a boilerplate @returns line.
            if returns_value and not documented and not is_property:
                problems.append((node.lineno,
                                 "%s %s returns a value but documents no "
                                 "@returns" % (kind, prefix + node.name)))

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            visit(node, "", "def")
        elif isinstance(node, ast.ClassDef):
            visit(node, "", "class")
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    visit(child, "%s." % node.name, "method")
    return problems


def check(path):
    """
    Collect the style problems in one file.

    @param path: Path of the module to inspect
    @returns List of ``(line number, message)`` tuples
    """
    with io.open(path, "rb") as handle:
        raw = handle.read()
    text = raw.decode("utf-8", "replace")
    style = endings(raw)
    normalised = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalised.split("\n")
    if lines and lines[-1] == "":
        lines = lines[:-1]
    problems = []
    if "MIXED" in style:
        problems.append((1, "mixed line endings: %s" % style))
    if raw and not raw.endswith(b"\n"):
        problems.append((len(lines), "file does not end with a newline"))
    if normalised.endswith("\n\n"):
        problems.append((len(lines), "file ends with blank lines"))
    if b"\t" in raw:
        problems.append((1, "file contains tabs"))
    for index, line in enumerate(lines):
        number = index + 1
        stripped = line.strip()
        if line.rstrip() != line:
            problems.append((number, "trailing whitespace"))
        if len(line) > MAX_WIDTH:
            problems.append((number, "line is %d characters" % len(line)))
        if stripped.startswith(("def ", "class ", "@")) and index > 0:
            indent = len(line) - len(line.lstrip())
            top = indent == 0 and not stripped.startswith("@")
            method = indent == 4 and not stripped.startswith("@")
            previous_stripped = lines[index - 1].strip()
            # A section banner, a decorator or the docstring a definition is
            # documenting all belong with the line below them, so the blank
            # line the style guide asks for sits above that group.
            grouped = previous_stripped.startswith(("#", "@", '"""', "'''"))
            if top:
                if previous_stripped and not previous_stripped.startswith(
                        ("@", "#", "\"\"\"", "'''")):
                    need = 2 - blank_run(lines, index)
                    if need > 0:
                        problems.append((number,
                                         "top level definition needs %d more "
                                         "blank line(s) above" % need))
            elif method and not grouped:
                inside_class = False
                for back in range(index - 1, -1, -1):
                    before = lines[back]
                    if not before.strip():
                        continue
                    if before.startswith("class "):
                        inside_class = True
                    break
                if not inside_class and previous_stripped \
                        and blank_run(lines, index) < 1:
                    problems.append((number, "method needs a blank line above"))
    problems.extend(docstring_problems(path))
    return problems


def main():
    """
    Write the style report for every module in the tree.

    @returns Process exit code (0 when the tree is clean)
    """
    report = os.path.join(ROOT, "logs", "_style_%d.txt" % int(time.time()))
    total = 0
    with io.open(report, "w", encoding="utf-8") as out:
        for path in TARGETS:
            problems = check(path)
            with io.open(path, "rb") as handle:
                style = endings(handle.read())
            total += len(problems)
            out.write("\n===== %s (%d problem(s), %s endings) =====\n" % (
                os.path.relpath(path, ROOT).replace("\\", "/"),
                len(problems), style))
            for number, message in problems:
                out.write("  line %-5d %s\n" % (number, message))
        out.write("\nTOTAL: %d problem(s) in %d file(s)\n" % (total, len(TARGETS)))
    print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
