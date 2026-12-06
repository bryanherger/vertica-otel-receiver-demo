"""Allow ``python -m vertica_otel`` to behave like the console script."""

from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
