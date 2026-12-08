"""FRAMEHALL Installer: system detection and guided installation of a FRAMEHALL server."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("framehall-installer")
except PackageNotFoundError:  # running from a source tree without installed metadata
    __version__ = "0.0.0+unknown"

__all__ = ["__version__"]
