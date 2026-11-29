"""Live / testnet executor — loads body from shipped app/_live_body.py only.

No network fetch. Ship _live_body.py with the repo (canonical LiveExecutor).
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_CACHE = Path(__file__).resolve().with_name("_live_body.py")


def _ensure_body() -> None:
    if not _CACHE.is_file() or _CACHE.stat().st_size < 10_000:
        raise RuntimeError(
            "app/_live_body.py missing or truncated. Restore from commit 8b0d7c62 "
            "or place full LiveExecutor source at app/_live_body.py."
        )
    source = _CACHE.read_text(encoding="utf-8")
    if "class LiveExecutor" not in source:
        raise RuntimeError("app/_live_body.py does not define LiveExecutor")


_ensure_body()
_spec = importlib.util.spec_from_file_location("app._live_body", _CACHE)
if _spec is None or _spec.loader is None:
    raise RuntimeError("Unable to create a trusted local LiveExecutor module spec")
_module = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = _module
_spec.loader.exec_module(_module)
LiveExecutor = _module.LiveExecutor
TERMINAL_ORDER_STATUSES = _module.TERMINAL_ORDER_STATUSES
__all__ = ["LiveExecutor"]
