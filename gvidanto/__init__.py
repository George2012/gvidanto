"""Gvidanto control module.

The package owns the state, the allowed transitions and every GitHub call of
the Gvidanto plugin. It uses the standard library only.
"""

__version__ = "0.1.0"

#: Version of the persisted state layout. Bumped on incompatible changes.
SCHEMA_VERSION = 1
