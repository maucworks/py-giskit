"""GISKit - Recipe-driven spatial data downloader.

Download spatial data for any location, any provider, anywhere.
"""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("pygiskit")
except PackageNotFoundError:
    __version__ = "0.0.0+unknown"

__all__ = ["__version__"]
