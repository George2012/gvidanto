"""Gvidanto control module.

The package owns the state, the allowed transitions and every GitHub call of
the Gvidanto plugin. It uses the standard library only.
"""

__version__ = "0.5.0"



def __getattr__(name: str) -> object:
    """``SCHEMA_VERSION``: the version of the persisted state layout, which :mod:`gvidanto.state` alone sets."""
    if name == "SCHEMA_VERSION":
        from gvidanto.state import SCHEMA

        return SCHEMA
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
