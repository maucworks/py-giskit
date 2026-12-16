"""Unsigned DPP collection manifests (``dpp-collection/1.0``).

Builds the working-state manifest over response bodies the caller
already holds: hashing, path rules, case-fold uniqueness, and
``manifest_id`` all come from ``dpp-spec`` (MIT), the single source of
truth. There is deliberately no second canonicalization here.

The result is unsigned (no ``signature`` key): the app signs it with
``dpp sign`` as a subprocess. Until then it is a working state: the
released CLI reports schema-fail on the missing signature (with
``manifest_id`` ok) and runs no source checks; after ``dpp sign`` it
reads fully green.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

__all__ = ["CollectionError", "build_collection"]


class CollectionError(ValueError):
    """A delivery cannot be built (setup or input problem)."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _check_timestamp(value: str, where: str) -> None:
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, TypeError) as e:
        raise CollectionError(
            f"{where}: invalid timestamp {value!r} (want YYYY-MM-DDTHH:MM:SSZ)"
        ) from e


def _check_name(name: Any) -> str:
    if not isinstance(name, str) or not name:
        raise CollectionError(f"source name must be a non-empty string, got {name!r}")
    if name.startswith("/"):
        raise CollectionError(f"source name must be relative, got {name!r}")
    if ".." in name.split("/"):
        raise CollectionError(f"source name must not contain '..', got {name!r}")
    if "\\" in name:
        raise CollectionError(
            f"source name must not contain backslashes (ZIP-slip on Windows), got {name!r}"
        )
    return name


def build_collection(
    sources: list[dict[str, Any]],
    *,
    tool: str = "giskit",
    session_id: str | None = None,
    signed_by: str = "giskit",
    created: str | None = None,
) -> dict[str, Any]:
    """Build an unsigned collection manifest over stored response bodies.

    Args:
        sources: One dict per downloaded body with required keys
            ``name`` (relative path of the stored body, D2 rule),
            ``url`` (collection endpoint the body was fetched from),
            ``body`` (the stored bytes; ``response_hash`` covers these),
            and optional ``fetch_time`` (defaults to ``created``),
            ``content_type``, ``server_manifest``, plus domain keys
            ``provider``, ``service``, ``layer``, ``features`` and
            ``received_hash`` (hash of the pre-canonical bytes) which
            land under ``extensions["gis-collection"]``.
        tool: Name of the collecting tool.
        session_id: Unique session id (generated when omitted).
        signed_by: Identity the app will sign with via ``dpp sign``.
        created: Manifest timestamp (now when omitted).

    Returns:
        Unsigned ``dpp-collection/1.0`` dict (no ``signature`` key).

    Raises:
        CollectionError: On missing keys, bad timestamps, illegal
            paths, names that collide under case folding, or an empty
            source list -- always before any byte is hashed. An empty
            manifest is never valid (the schema requires at least one
            source), so it fails here instead of shipping.
        ImportError: If the ``dpp`` extra (Python 3.12+) is not installed.
    """
    from giskit.provenance import require_spec

    if not sources:
        raise CollectionError("at least one source is required")

    spec = require_spec()

    stamp = created or _utc_now()
    _check_timestamp(stamp, "created")

    # First pass: validate everything (keys, types, timestamps, paths)
    # before a single byte is hashed.
    checked: list[dict[str, Any]] = []
    artifacts: list[dict[str, str]] = []
    for index, source in enumerate(sources):
        where = f"sources[{index}]"
        try:
            body = source["body"]
            url = source["url"]
            name = _check_name(source.get("name"))
        except KeyError as e:
            raise CollectionError(f"{where}: missing required key {e}") from e
        if not isinstance(body, (bytes, bytearray, memoryview)):
            raise CollectionError(f"{where}: body must be bytes, got {type(body).__name__}")
        if not isinstance(url, str) or not url:
            raise CollectionError(f"{where}: url must be a non-empty string")
        fetch_time = source.get("fetch_time", stamp)
        _check_timestamp(fetch_time, f"{where}.fetch_time")
        checked.append(source)
        artifacts.append({"path": name})

    problems = spec.check_paths(artifacts)
    if problems:
        detail = "; ".join(f"{path}: {problem}" for path, problem in sorted(problems.items()))
        raise CollectionError(f"invalid source names: {detail}")

    # Second pass: hash the validated bodies and assemble the manifest.
    entries: list[dict[str, Any]] = []
    gis_sources: list[dict[str, Any]] = []
    for source in checked:
        name = source["name"]
        body = source["body"]
        entry: dict[str, Any] = {
            "name": name,
            "url": source["url"],
            "fetch_time": source.get("fetch_time", stamp),
        }
        response_hash, response_size = spec.hash_bytes(bytes(body))
        entry["response_hash"] = response_hash
        entry["response_size"] = response_size
        if source.get("content_type") is not None:
            entry["content_type"] = source["content_type"]
        if source.get("server_manifest") is not None:
            entry["server_manifest"] = source["server_manifest"]
        entries.append(entry)

        gis: dict[str, Any] = {}
        for key in ("provider", "service", "layer", "features", "received_hash"):
            if source.get(key) is not None:
                gis[key] = source[key]
        if gis:
            gis_sources.append(gis)

    manifest: dict[str, Any] = {
        "schema": "dpp-collection/1.0",
        "created": stamp,
        "tool": tool,
        "session_id": session_id or f"giskit-{uuid4().hex[:8]}",
        "sources": entries,
        "signed_by": signed_by,
    }
    if gis_sources:
        manifest["extensions"] = {"gis-collection": {"sources": gis_sources}}
    manifest["manifest_id"] = spec.manifest_id(manifest)
    return manifest
