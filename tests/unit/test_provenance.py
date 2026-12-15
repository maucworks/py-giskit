"""Tests for giskit.provenance (DPP manifest builders, MIT-only zone).

P-0: package skeleton, import rule, and the optional `dpp` extra.
P-1 extends this module with builder tests (golden, tamper/missing,
duplicate names). No signing code and no key fixtures live here by
design: signing stays `dpp sign` (GPL CLI) in the app.
"""

import re
from pathlib import Path

import pytest


def _need_spec():
    """dpp_spec (the `dpp` extra); skips tests when absent."""
    return pytest.importorskip("dpp_spec", reason="needs the 'dpp' extra")


# Import rule from plans/PLAN-dpp-spec-adoptie.md: giskit/provenance
# imports only `dpp_spec` (MIT) and the stdlib. Anything key- or
# signing-shaped, or the GPL CLI package, fails this test.
BANNED_IMPORT_ROOTS = frozenset(
    {
        "data_provenance_protocol",
        "gnupg",
        "gpg",
        "openssl",
        "cryptography",
        "Crypto",
        "nacl",
        "keyring",
        "secrets",
    }
)

_IMPORT_RE = re.compile(r"^\s*(?:import|from)\s+([a-zA-Z0-9_\.]+)")


def _imported_roots(path: Path) -> set[str]:
    roots: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.split("#", 1)[0]
        match = _IMPORT_RE.match(stripped)
        if match:
            roots.add(match.group(1).split(".")[0])
    return roots


def test_provenance_import_rule():
    """Only dpp_spec (MIT) and stdlib may be imported here."""
    package = Path(__file__).resolve().parents[2] / "giskit" / "provenance"
    assert package.is_dir(), f"missing package dir: {package}"
    for module in sorted(package.glob("*.py")):
        roots = _imported_roots(module)
        assert not (roots & BANNED_IMPORT_ROOTS), (
            f"{module.name} imports forbidden modules: " f"{sorted(roots & BANNED_IMPORT_ROOTS)}"
        )
        dpp_imports = {root for root in roots if "dpp" in root}
        assert dpp_imports <= {
            "dpp_spec"
        }, f"{module.name} imports unexpected dpp modules: {sorted(dpp_imports)}"


def test_require_spec_resolves():
    """The pinned extra resolves to a spec package with a version."""
    from giskit import provenance

    spec = _need_spec()
    assert spec is provenance.require_spec()
    assert isinstance(spec.__version__, str) and spec.__version__


def test_require_spec_missing_extra(monkeypatch):
    """Without the dpp extra the error tells how to install it."""
    import sys

    from giskit import provenance

    monkeypatch.setitem(sys.modules, "dpp_spec", None)
    with pytest.raises(ImportError, match="needs the 'dpp' extra"):
        provenance.require_spec()
