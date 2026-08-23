"""Make the standalone frontend modules importable in focused tests."""

import sys
from pathlib import Path

FRONTEND_ROOT = str(Path(__file__).resolve().parents[1])
if FRONTEND_ROOT not in sys.path:
    sys.path.insert(0, FRONTEND_ROOT)
