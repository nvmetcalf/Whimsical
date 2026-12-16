"""Grep helper: ``python tools/dev/_grep.py <file> <pattern> [pattern...]``.

Matches are written to a timestamped report (the terminal cannot be trusted to
show long output) and the report path is printed.
"""
import io
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main(argv):
    """
    Search one file for each pattern, one report line per hit.

    @param argv: ``[path, pattern, ...]`` after the script name
    @returns Process exit code
    """
    if len(argv) < 2:
        print("usage: _grep.py <file> [pattern ...]")
        return 2
    path = argv[0]
    if not os.path.isabs(path):
        path = os.path.join(ROOT, path)
    patterns = argv[1:] or [r"."]
    with io.open(path, encoding="utf-8", errors="replace") as handle:
        lines = handle.read().splitlines()
    report = os.path.join(ROOT, "logs", "_grep_%d.txt" % int(time.time()))
    with io.open(report, "w", encoding="utf-8") as out:
        for pattern in patterns:
            out.write("\n===== %s :: %s =====\n" % (
                os.path.basename(path), pattern))
            try:
                regex = re.compile(pattern)
            except re.error as exc:
                out.write("  bad pattern: %s\n" % exc)
                continue
            hits = 0
            for index, line in enumerate(lines, start=1):
                if regex.search(line):
                    hits += 1
                    out.write("%5d: %s\n" % (index, line.rstrip()[:150]))
            if not hits:
                out.write("  (no matches)\n")
    print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
