"""
WHIMSICAL FOREST - Application Entry Point

Everything the game needs lives in :mod:`app_core`; this module only makes sure
the ``src`` directory is importable (so ``python src/main.py`` works as well as
``python -m src.main`` or the repository's root ``main.py`` launcher) and then
hands control over.

Run ``python src/main.py --help`` for the list of command line switches.
"""
import os
import sys

_SRC = os.path.dirname(os.path.abspath(__file__))
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from app_core import main  # noqa: E402  (the path setup above must run first)

__all__ = ["main"]


if __name__ == "__main__":
    sys.exit(main())
