"""Keep the public app factory available without loading HTTP for DTO imports."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .routes import create_app as create_app

__all__ = ["create_app"]


def __getattr__(name: str):
    if name == "create_app":
        from .routes import create_app

        return create_app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
