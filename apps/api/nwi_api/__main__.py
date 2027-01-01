"""Allow ``python -m nwi_api`` to start the API server."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
