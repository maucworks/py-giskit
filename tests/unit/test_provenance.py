"""Tests for giskit.provenance (DPP manifest builders, MIT-only zone).

P-0: package skeleton, import rule, and the optional `dpp` extra.
P-1 extends this module with builder tests (vectors, tamper/missing,
duplicate names). No signing code and no key fixtures live here by
design: signing stays `dpp sign` (GPL CLI) in the app.
"""

import re
from pathlib import Path

import pytest


def _need_spec():
    """dpp_spec (the `dpp` extra); skips builder tests when absent."""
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


def test_facade_lazy_exports():
    """The facade exposes the builder; importing the package is enough."""
    from giskit import provenance
    from giskit.provenance import collection as collection_module

    assert provenance.build_collection is collection_module.build_collection
    assert provenance.CollectionError is collection_module.CollectionError
    assert issubclass(provenance.CollectionError, ValueError)


# P-1: builder tests. Bodies are canonical GeoJSON extracts the way the
# worker writes them (sorted keys, compact separators, trailing newline).
BODY_BGT = b'{"features": [], "type": "FeatureCollection"}\n'
BODY_WATER = (
    b'{"features": [{"geometry": null, "properties": {"id": 0},'
    b' "type": "Feature"}], "type": "FeatureCollection"}\n'
)
# Independent reference (shasum -a 256 on the same bytes):
#   3d95fb9f48aa48f66e8f60d74284480d07b46051078576e84700da76f6e810b1  (46 B)
#   911a14dfbc6c1c706625058a1a20a19dfbadc2de595411a0352638a246fd8669  (108 B)

STAMP = "2026-12-10T14:02:11Z"


def _sources(**overrides):
    first = {
        "name": "responses/bgt_wegdeel.geojson",
        "url": "https://api.pdok.nl/lv/bgt/ogc/v1_0/collections/wegdeel",
        "fetch_time": STAMP,
        "body": BODY_BGT,
        "provider": "pdok",
        "service": "bgt",
        "layer": "wegdeel",
        "features": 0,
        "received_hash": "sha256:aaa",
    }
    second = {
        "name": "responses/bgt_waterdeel.geojson",
        "url": "https://api.pdok.nl/lv/bgt/ogc/v1_0/collections/waterdeel",
        "fetch_time": STAMP,
        "body": BODY_WATER,
        "provider": "pdok",
        "service": "bgt",
        "layer": "waterdeel",
        "features": 1,
        "received_hash": "sha256:bbb",
    }
    first.update(overrides.pop("first", {}))
    second.update(overrides.pop("second", {}))
    assert not overrides
    return [first, second]


def test_build_collection_hashes_and_shape():
    """Hashes cover the stored bodies; unsigned output has no signature."""
    from giskit.provenance import build_collection

    spec = _need_spec()
    manifest = build_collection(
        _sources(),
        tool="onderlegger-test",
        session_id="test-001",
        signed_by="Test <test@mauc.nl>",
        created=STAMP,
    )
    assert manifest["schema"] == "dpp-collection/1.0"
    assert manifest["created"] == STAMP
    assert manifest["tool"] == "onderlegger-test"
    assert manifest["session_id"] == "test-001"
    assert manifest["signed_by"] == "Test <test@mauc.nl>"
    assert "signature" not in manifest
    assert manifest["manifest_id"].startswith("urn:sha256:")

    first, second = manifest["sources"]
    assert first["response_hash"] == (
        "sha256:3d95fb9f48aa48f66e8f60d74284480d07b46051078576e84700da76f6e810b1"
    )
    assert first["response_size"] == 46
    assert second["response_hash"] == (
        "sha256:911a14dfbc6c1c706625058a1a20a19dfbadc2de595411a0352638a246fd8669"
    )
    assert second["response_size"] == 108

    gis = manifest["extensions"]["gis-collection"]["sources"]
    assert gis[0]["provider"] == "pdok"
    assert gis[0]["layer"] == "wegdeel"
    assert gis[0]["received_hash"] == "sha256:aaa"

    # manifest_id is derived and stable, never covering itself.
    assert manifest["manifest_id"] == spec.recompute_id(manifest)["manifest_id"]


def test_build_collection_golden_manifest_id():
    """Byte-stable output: any drift in canonicalization breaks this."""
    from giskit.provenance import build_collection

    _need_spec()
    manifest = build_collection(
        _sources(),
        tool="onderlegger-test",
        session_id="test-001",
        signed_by="Test <test@mauc.nl>",
        created=STAMP,
    )
    assert (
        manifest["manifest_id"]
        == "urn:sha256:d93b5ba8294b83c49c41858df9dbb3526f17cbd0f90d1fd54c18ef1ba6b83539"
    )


def test_tampered_body_changes_hash_and_id():
    """Flipping one byte fails exactly that source (new hash, new id)."""
    from giskit.provenance import build_collection

    _need_spec()
    good = build_collection(_sources(), tool="t", session_id="s", signed_by="s", created=STAMP)
    tampered = dict(_sources()[0])
    raw = bytearray(tampered["body"])
    raw[10] = raw[10] ^ 0xFF
    tampered["body"] = bytes(raw)
    bad = build_collection(
        [tampered, _sources()[1]], tool="t", session_id="s", signed_by="s", created=STAMP
    )
    assert bad["sources"][0]["response_hash"] != good["sources"][0]["response_hash"]
    assert bad["sources"][1] == good["sources"][1]
    assert bad["manifest_id"] != good["manifest_id"]


def test_duplicate_names_fail_before_hashing():
    """Exact duplicates and case-fold collisions are rejected."""
    from giskit.provenance import CollectionError, build_collection

    _need_spec()
    sources = _sources()
    sources[1]["name"] = sources[0]["name"]
    with pytest.raises(CollectionError, match="duplicate path"):
        build_collection(sources, created=STAMP)

    sources = _sources()
    sources[1]["name"] = "responses/BGT_WEGDEEL.geojson"
    with pytest.raises(CollectionError, match="collides"):
        build_collection(sources, created=STAMP)


def test_rejects_bad_input():
    """Missing keys, bad timestamps, and non-relative names fail."""
    from giskit.provenance import CollectionError, build_collection

    _need_spec()
    with pytest.raises(CollectionError, match="missing required key"):
        build_collection([{"name": "responses/a.geojson"}], created=STAMP)
    with pytest.raises(CollectionError, match="invalid timestamp"):
        build_collection(_sources(first={"fetch_time": "not-a-time"}), created=STAMP)
    with pytest.raises(CollectionError, match="relative"):
        build_collection(_sources(first={"name": "/abs/a.geojson"}), created=STAMP)
    with pytest.raises(CollectionError, match=r"\.\."):
        build_collection(_sources(first={"name": "responses/../a.geojson"}), created=STAMP)
    with pytest.raises(CollectionError, match="must be bytes"):
        build_collection(_sources(first={"body": "not-bytes"}), created=STAMP)
    with pytest.raises(CollectionError, match=r"backslashes"):
        build_collection(_sources(first={"name": "responses\\bgt_wegdeel.geojson"}), created=STAMP)
    with pytest.raises(CollectionError, match="at least one source"):
        build_collection([], created=STAMP)


def test_extensions_omitted_without_domain_keys():
    """Pure-domain use: no provider details, no extensions key."""
    from giskit.provenance import build_collection

    _need_spec()
    manifest = build_collection(
        [
            {
                "name": "responses/a.geojson",
                "url": "https://example.test/collections/a",
                "body": BODY_BGT,
            }
        ],
        created=STAMP,
    )
    assert "extensions" not in manifest
    assert manifest["sources"][0]["fetch_time"] == STAMP
    assert manifest["session_id"].startswith("giskit-")


def test_require_spec_missing_extra(monkeypatch):
    """Without the dpp extra the error tells how to install it."""
    import sys

    from giskit import provenance

    monkeypatch.setitem(sys.modules, "dpp_spec", None)
    with pytest.raises(ImportError, match="needs the 'dpp' extra"):
        provenance.require_spec()
