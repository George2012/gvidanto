#!/usr/bin/env python3
"""Launcher for the Gvidanto control module.

Run it by absolute path from any current directory::

    python "<plugin root>/scripts/gvidanto.py" doctor

The module is resolved relative to this file, never relative to the current
directory, so the plugin cannot mistake the user's project for itself.
"""

import os
import sys

if sys.version_info < (3, 11):
    sys.stderr.write(
        "Gvidanto needs Python 3.11 or newer; this interpreter is %d.%d.\n"
        % (sys.version_info[0], sys.version_info[1])
    )
    sys.exit(2)

# Diagnostics promise to change nothing, and an installed plugin directory
# may be read-only: do not write bytecode caches next to the sources.
sys.dont_write_bytecode = True

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)

# Python puts the script directory first on sys.path. This file is named
# like the package, so that entry must not win over the real package.
sys.path[:] = [p for p in sys.path if os.path.abspath(p or os.curdir) != _HERE]
sys.path.insert(0, _ROOT)

from gvidanto.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
