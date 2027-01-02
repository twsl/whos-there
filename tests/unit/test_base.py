import re

from whos_there.__about__ import __version__


def test_version_exists() -> None:
    assert __version__ is not None


def test_version_is_semver() -> None:
    assert re.fullmatch(
        r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?",
        __version__,
    )
