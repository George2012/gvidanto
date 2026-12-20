"""Allow ``python -m gvidanto`` when the plugin root is on ``sys.path``."""

import sys

from gvidanto.cli import main

if __name__ == "__main__":
    sys.exit(main())
