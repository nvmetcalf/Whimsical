"""
WHIMSICAL FOREST - Root Launcher

Everything the game needs lives in :mod:`src.app_core`.  This file only makes
the repository's top level runnable - ``python main.py`` - by putting ``src``
on the import path and handing over to :func:`app_core.main`.  ``python
src/main.py`` and ``python -m src.main`` do exactly the same thing.

Run ``python main.py --help`` for the list of command line switches.
"""
import os
import sys

_SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from app_core import main  # noqa: E402  (the path setup above must run first)

__all__ = ["main"]


if __name__ == "__main__":
    sys.exit(main())
