"""Entry point used by PyInstaller to build a single-file edit_cubed executable."""

import sys

from edit_cubed.app import main

if __name__ == "__main__":
    sys.exit(main())
