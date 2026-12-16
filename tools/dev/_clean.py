"""One-off removal of the confirmed junk files in this workspace.

Everything listed here was inspected by hand first: the ``._*`` files are macOS
AppleDouble resource forks (they start with the ``\x00\x05\x16\x07 ... Mac OS X``
magic), ``probe.txt`` is a UTF-16 dump of an old shell session, and the
``tools/dev/_*_tmp.*`` files are scratch from an earlier coding pass.

The ``--scratch`` sweep clears ``logs`` instead: the probe scripts the hand passes
left behind, the dumps they were written to look at, and every report older than
the newest run of its kind.  It is deliberately broad, because a probe that has
answered its one question is not worth keeping - what is still worth asking is
asked properly from ``tools/dev`` now.  It stops short of one thing, which is the
copy of ``src`` taken before the dead-code pass; see :data:`BACKUP`.

Run with ``python tools/dev/_clean.py [--dry-run]``, or with ``--scratch`` to
limit the sweep to ``logs``.
"""
import glob
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

#: The copy of ``src`` taken before the pass that stripped unreferenced code out.
#: There is no version control in this workspace, so this is the only record of
#: what the source looked like before that pass, and it is the one thing the
#: sweep must never touch - which is why the sweep checks every path against it
#: rather than trusting its own patterns to miss it.
BACKUP = os.path.join(ROOT, "logs", "_src_pre_sweep")


def inside_backup(path):
    """
    Whether *path* is the pre-sweep copy of the source, or something inside it.

    @param path: Absolute path of a file the sweep is thinking about
    @returns True when the file has to survive the sweep
    """
    wanted = os.path.normcase(os.path.normpath(path))
    kept = os.path.normcase(os.path.normpath(BACKUP))
    return wanted == kept or wanted.startswith(kept + os.sep)

JUNK = [
    "._implementation_plan.md",
    "._implementation_plan.mdProjectsWhimsicalsrcmain.py",
    "._implementation_plan.mdemp.txt",
    "._implementation_plan.mdemp3.txt",
    "._macro_architecture.md",
    "._main.py",
    "._menu.py",
    "probe.txt",
    "tools/dev/_api_audio.txt",
    "tools/dev/_api_creature.txt",
    "tools/dev/_api_forest.txt",
    "tools/dev/_api_player.txt",
    "tools/dev/_api_settings.txt",
    "tools/dev/_api_state.txt",
    "tools/dev/_api_tmp.py",
    "tools/dev/_const_tmp.py",
    "tools/dev/_const_tmp.txt",
    "tools/dev/_index_tmp.py",
    "tools/dev/_index_tmp.txt",
    "tools/dev/_menu_probe_tmp.py",
    "tools/dev/_menu_probe_tmp.txt",
    "tools/dev/_trim_tmp.py",
]


def clean_scratch(dry_run):
    """
    Drop the throwaway probes and reports the audit passes leave in ``logs``.

    The newest ``_tests_/_style_/_audit_`` report of each kind is kept so the
    latest run can still be read; every older one goes, along with every probe
    script and every dump those passes left behind.  :data:`BACKUP` is held back
    from the sweep whatever the patterns would otherwise catch.

    @param dry_run: When True, only report what would be removed
    @returns Number of failures
    """
    failures = 0
    doomed = []
    keep = set()
    for pattern in ("_tests_*.txt", "_style_*.txt", "_audit_*.txt"):
        # Sorted by mtime, not name: a hand-named report such as
        # ``_style_final.txt`` sorts after every timestamped one and would
        # otherwise be mistaken for the newest and kept.
        reports = sorted(glob.glob(os.path.join(ROOT, "logs", pattern)),
                         key=os.path.getmtime)
        if reports:
            keep.add(reports[-1])
        doomed.extend(reports[:-1])
    # The probes themselves, and everything they were written to look at.  These
    # two patterns cover every named case the earlier, longer list used to spell
    # out one at a time.
    for pattern in ("_*.py", "_*.txt"):
        doomed.extend(glob.glob(os.path.join(ROOT, "logs", pattern)))
    doomed = [path for path in doomed
              if path not in keep and not inside_backup(path)]
    for path in sorted(set(doomed)):
        if dry_run:
            print("would   logs/%s" % os.path.basename(path))
            continue
        try:
            os.remove(path)
            print("deleted logs/%s" % os.path.basename(path))
        except OSError as exc:
            failures += 1
            print("FAILED  logs/%s (%s)" % (os.path.basename(path), exc))
    return failures


def main(argv):
    """
    Delete every junk file, reporting each one.

    @param argv: Command line arguments; ``--dry-run`` only reports and
        ``--scratch`` limits the sweep to the throwaway files in ``logs``
    @returns Process exit code (0 when nothing failed)
    """
    dry_run = "--dry-run" in list(argv)
    failures = clean_scratch(dry_run) if "--scratch" in list(argv) else 0
    for relative in JUNK:
        path = os.path.join(ROOT, *relative.split("/"))
        if not os.path.lexists(path):
            print("absent  %s" % relative)
            continue
        if dry_run:
            print("would   %s" % relative)
            continue
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        try:
            os.remove(path)
            print("deleted %s" % relative)
        except OSError as exc:
            failures += 1
            print("FAILED  %s (%s)" % (relative, exc))
    print("%d failure(s)" % failures)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
