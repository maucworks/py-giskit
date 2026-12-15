"""Provenance helpers for DPP collection manifests (MIT-only zone).

This package is the single source of truth importers use when they
*build* DPP manifests. It implements no signing, handles no keys, and
knows no signing-backend names.

Import rule (see plans/PLAN-dpp-spec-adoptie.md § "Waar het thuishoort"
and the library README): this package imports **only** `dpp-spec`
(MIT) and the standard library. It never imports
`data-provenance-protocol` (GPL), key tooling (`gpg`, `openssl`, ...),
or any provider. Core never imports this package; the app calls it and
signs the result with `dpp sign` as a subprocess.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from giskit.provenance.collection import CollectionError, build_collection

__all__ = [
    "CollectionError",
    "DPP_SPEC_MIN_VERSION",
    "build_collection",
    "require_spec",
]

DPP_SPEC_MIN_VERSION = "1.0.1"


def require_spec() -> Any:
    """Import and return the ``dpp_spec`` package (MIT).

    The ``dpp`` extra is optional: without it everything else keeps
    working. Call this at the start of any builder so a missing extra
    fails with an actionable message instead of an ImportError deep in
    the call stack.

    Raises:
        ImportError: If the ``dpp`` extra is not installed (it needs
            Python 3.12+: on older Pythons the extra resolves to
            nothing, so install there also fails with this message).
    """
    try:
        import dpp_spec
    except ImportError as e:
        raise ImportError(
            "giskit.provenance needs the 'dpp' extra on Python 3.12+ "
            "(poetry install --extras dpp / pip install 'pygiskit[dpp]; python_version >= \"3.12\"')"
        ) from e
    return dpp_spec


def __getattr__(name: str) -> Any:
    """Lazy facade: importing this package never requires ``dpp_spec``."""
    if name in {"build_collection", "CollectionError"}:
        from giskit.provenance import collection as _collection

        return getattr(_collection, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
