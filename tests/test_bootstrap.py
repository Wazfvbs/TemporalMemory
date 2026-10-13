"""Checks that the editable package and test runner work together."""

from importlib.metadata import version

import temporal_memory


def test_editable_package_is_importable() -> None:
    assert version("temporal-memory") == temporal_memory.__version__
