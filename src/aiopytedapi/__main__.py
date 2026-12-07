"""``python -m aiopytedapi``: the command line (see :mod:`aiopytedapi.cli`)."""

import sys

from .cli import main

if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
