"""Whitespace tidy pass: blank lines, trailing spaces, final newline.

Run with ``python tools/dev/_tidy.py [--dry-run]``.  Only whitespace changes:
CRLF line endings are preserved, code is never re-flowed.  Uses :mod:`ast` to
find real top level definitions so text inside strings is never mistaken for
code.
"""
import ast
import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TARGETS = []
for folder in ("src", "tools", "."):
    directory = os.path.join(ROOT, folder)
    if not os.path.isdir(directory):
        continue
    for name in sorted(os.listdir(directory)):
        if name.endswith(".py") and not name.startswith(("._", "_")):
            TARGETS.append(os.path.join(directory, name))


def group_start(lines, node):
    """
    First line of a definition, counting its decorators and banner comment.

    @param lines: File lines (LF normalised, no trailing newline)
    @param node: ast.FunctionDef / AsyncFunctionDef / ClassDef to locate
    @returns Zero based index of the first line belonging to the definition
    """
    index = node.lineno - 1
    for decorator in node.decorator_list:
        index = min(index, decorator.lineno - 1)
    # A banner comment glued to the definition belongs to it, so the blank
    # lines the style guide asks for go above the comment, not below it.
    while index > 0 and lines[index - 1].strip().startswith("#"):
        index -= 1
    return index


def blank_run(lines, index):
    """
    Count blank lines immediately above *index*.

    @param lines: File lines (LF normalised)
    @param index: Zero based line index to look above
    @returns Number of consecutive blank lines
    """
    count = 0
    cursor = index - 1
    while cursor >= 0 and not lines[cursor].strip():
        count += 1
        cursor -= 1
    return count


def tidy(text):
    """
    Apply the whitespace rules to one module's source.

    @param text: Source text with LF line endings
    @returns Tuple of ``(new text, list of change descriptions)``
    """
    changes = []
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines = lines[:-1]

    stripped = [line.rstrip() for line in lines]
    if stripped != lines:
        changes.append("trimmed trailing whitespace on %d line(s)"
                       % sum(1 for before, after in zip(lines, stripped)
                             if before != after))
    lines = stripped

    tree = ast.parse("\n".join(lines) + "\n")
    inserts = {}
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                                 ast.ClassDef)):
            continue
        index = group_start(lines, node)
        if index == 0:
            continue
        needed = 2 - blank_run(lines, index)
        if needed > 0:
            inserts[index] = max(needed, inserts.get(index, 0))
    if inserts:
        rebuilt = []
        for index, line in enumerate(lines):
            rebuilt.extend([""] * inserts.get(index, 0))
            rebuilt.append(line)
        lines = rebuilt
        changes.append("added blank lines above %d top level definition(s)"
                       % len(inserts))

    collapsed = []
    blanks = 0
    for line in lines:
        if not line:
            blanks += 1
            if blanks > 2:
                continue
        else:
            blanks = 0
        collapsed.append(line)
    if len(collapsed) != len(lines):
        changes.append("collapsed %d run-away blank line(s)"
                       % (len(lines) - len(collapsed)))
    lines = collapsed
    while lines and not lines[-1]:
        lines.pop()
    result = "\n".join(lines) + "\n"
    if result != text:
        if not text.endswith("\n"):
            changes.append("added the missing final newline")
        elif text.endswith("\n\n"):
            changes.append("removed the blank lines at end of file")
    return result, changes


def main(argv):
    """
    Rewrite every module in place (or report what would change).

    @param argv: Command line arguments; ``--dry-run`` only reports
    @returns Process exit code
    """
    dry_run = "--dry-run" in list(argv)
    touched = 0
    for path in TARGETS:
        with io.open(path, "rb") as handle:
            raw = handle.read()
        text = raw.decode("utf-8")
        normalised = text.replace("\r\n", "\n")
        result, changes = tidy(normalised)
        if not changes:
            continue
        touched += 1
        print("%-32s %s" % (os.path.relpath(path, ROOT).replace("\\", "/"),
                            "; ".join(changes)))
        if dry_run:
            continue
        payload = result.replace("\n", "\r\n") if b"\r\n" in raw else result
        with io.open(path, "wb") as handle:
            handle.write(payload.encode("utf-8"))
    print("%d file(s) %s" % (touched, "would change" if dry_run else "updated"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
