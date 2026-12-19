"""Run a coroutine from synchronous entry points (CLI, Alembic, tests).

psycopg 3 cannot use asyncio's default Windows event loop (Proactor). On
Windows this helper therefore runs the coroutine on a `SelectorEventLoop`; on
Linux and WSL it is plain `asyncio.run`. Nothing happens at import time.
"""

import asyncio
import sys
from collections.abc import Coroutine
from typing import Any


def run_async[T](main: Coroutine[Any, Any, T]) -> T:
    """Run `main` to completion on a new event loop compatible with psycopg."""
    if sys.platform == "win32":
        return asyncio.run(main, loop_factory=asyncio.SelectorEventLoop)
    return asyncio.run(main)
