"""Source attribution metadata and output serializers."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Iterable, Sequence

logger = logging.getLogger(__name__)


def _attr(obj: Any, name: str, default: Any = None) -> Any:
    """Read a field from either a mapping or an object."""
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


@dataclass(frozen=True)
class SourceAttribution:
    """Attribution and license metadata for one provider service."""

    provider: str
    service: str
    layers: tuple[str, ...] = ()
    source_url: str | None = None
    attribution: str | None = None
    attribution_url: str | None = None
    license: str | None = None
    license_url: str | None = None
    changes: str = ""

    @classmethod
    def from_metadata(
        cls,
        provider: str,
        service: str,
        metadata: dict[str, Any],
        service_info: dict[str, Any],
        layers: Iterable[str] = (),
    ) -> "SourceAttribution":
        """Build a source record, allowing service metadata to override defaults."""
        values = {
            key: service_info.get(key, metadata.get(key))
            for key in ("attribution", "attribution_url", "license", "license_url")
        }
        return cls(
            provider=provider,
            service=service,
            layers=tuple(dict.fromkeys(layers)),
            source_url=service_info.get("url") or metadata.get("homepage"),
            **values,
        )

    def with_layers(self, layers: Iterable[str]) -> "SourceAttribution":
        """Return a copy bound to actual output layer names."""
        return replace(self, layers=tuple(dict.fromkeys(layers)))

    def with_changes(self, changes: str) -> "SourceAttribution":
        """Return a copy describing transformations for one output artifact."""
        return replace(self, changes=changes)

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-compatible dictionary."""
        data: dict[str, Any] = {
            "provider": self.provider,
            "service": self.service,
            "layers": list(self.layers),
            "source_url": self.source_url,
            "attribution": self.attribution,
            "attribution_url": self.attribution_url,
            "license": self.license,
            "license_url": self.license_url,
        }
        if self.changes:
            data["changes"] = self.changes
        return data

    @classmethod
    async def from_provider(
        cls, provider: Any, dataset: Any, layers: Iterable[str] = ()
    ) -> "SourceAttribution":
        """Resolve a source record through a provider's public metadata API."""
        service = _attr(dataset, "service") or _attr(dataset, "provider")
        provider_name = _attr(dataset, "provider")

        async def _resolve(value: Any) -> dict[str, Any]:
            if asyncio.iscoroutine(value):
                value = await value
            if not isinstance(value, dict):
                return {}
            return {k: v for k, v in value.items() if v is None or isinstance(v, str)}

        try:
            metadata = await _resolve(provider.get_metadata())
        except Exception as e:
            logger.warning("Could not read metadata for source attribution: %s", e)
            metadata = {}

        try:
            service_info = await _resolve(provider.get_service_info(service))
        except Exception as e:
            logger.warning("Could not read service info for source attribution: %s", e)
            service_info = {}

        return cls.from_metadata(
            provider=provider_name,
            service=service,
            metadata=metadata,
            service_info=service_info,
            layers=layers,
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SourceAttribution":
        """Deserialize a source record from JSON or GeoPackage values."""
        return cls(
            provider=data["provider"],
            service=data["service"],
            layers=tuple(data.get("layers") or ()),
            source_url=data.get("source_url"),
            attribution=data.get("attribution"),
            attribution_url=data.get("attribution_url"),
            license=data.get("license"),
            license_url=data.get("license_url"),
            changes=data.get("changes") or "",
        )


def merge_sources(sources: Iterable[SourceAttribution]) -> list[SourceAttribution]:
    """Merge duplicate provider/service records while preserving layer order."""
    merged: dict[tuple[Any, ...], SourceAttribution] = {}
    for source in sources:
        key = (
            source.provider,
            source.service,
            source.source_url,
            source.attribution,
            source.attribution_url,
            source.license,
            source.license_url,
            source.changes,
        )
        if key in merged:
            merged[key] = merged[key].with_layers((*merged[key].layers, *source.layers))
        else:
            merged[key] = source.with_layers(source.layers)
    return list(merged.values())


def combine_sources(
    existing: Iterable[SourceAttribution], incoming: Iterable[SourceAttribution]
) -> list[SourceAttribution]:
    """Merge incoming records into existing ones, ignoring transformation text.

    Used when appending to an existing artifact: preserves attribution for
    layers written by earlier runs while refreshing the changes description.
    """
    merged: dict[tuple[Any, ...], SourceAttribution] = {}
    order: list[tuple[Any, ...]] = []
    for source in (*existing, *incoming):
        key = (
            source.provider,
            source.service,
            source.source_url,
            source.attribution,
            source.attribution_url,
            source.license,
            source.license_url,
        )
        if key not in merged:
            order.append(key)
            merged[key] = source
        else:
            merged[key] = merged[key].with_layers((*merged[key].layers, *source.layers))
            if source.changes:
                merged[key] = merged[key].with_changes(source.changes)
    return [merged[key] for key in order]


def with_changes(sources: Sequence[SourceAttribution], changes: str) -> list[SourceAttribution]:
    """Apply an artifact-specific transformation description to all sources."""
    return [source.with_changes(changes) for source in sources]


def format_sources_text(sources: Sequence[SourceAttribution]) -> str:
    """Format source records as human-readable attribution text."""
    blocks = []
    for source in sources:
        lines = [f"{source.provider}/{source.service}"]
        if source.layers:
            lines.append(f"Layers: {', '.join(source.layers)}")
        if source.source_url:
            lines.append(f"Source: {source.source_url}")
        if source.attribution:
            lines.append(f"Attribution: {source.attribution}")
        if source.attribution_url:
            lines.append(f"Copyright: {source.attribution_url}")
        if source.license:
            license_line = f"License: {source.license}"
            if source.license_url:
                license_line += f" — {source.license_url}"
            lines.append(license_line)
        if source.changes:
            lines.append(f"Changes: {source.changes}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def write_sources_json(path: Path, sources: Sequence[SourceAttribution]) -> None:
    """Write versioned, machine-readable source metadata."""
    payload = {
        "giskit_sources_version": 1,
        "sources": [source.to_dict() for source in sources],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read_sources_json(path: Path) -> list[SourceAttribution]:
    """Read source metadata written by :func:`write_sources_json`."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("giskit_sources_version") != 1:
        raise ValueError(f"Unsupported sources metadata in {path}")
    return [SourceAttribution.from_dict(item) for item in payload["sources"]]


def _last_non_whitespace(file_obj: Any, limit: int) -> int:
    """Byte offset of the last non-whitespace byte before ``limit``."""
    pos = limit
    while pos > 0:
        start = max(0, pos - 65536)
        file_obj.seek(start)
        chunk = file_obj.read(pos - start)
        stripped = chunk.rstrip(b" \t\r\n")
        if stripped:
            return start + len(stripped) - 1
        pos = start
    raise ValueError("Empty GeoJSON document")


def write_geojson_sources(path: Path, sources: Sequence[SourceAttribution]) -> None:
    """Embed source records as a GeoJSON foreign member without loading features."""
    if not sources:
        return

    encoded = json.dumps([source.to_dict() for source in sources], ensure_ascii=False).encode(
        "utf-8"
    )
    # A second call on an already attributed file needs replacement rather
    # than a duplicate foreign member. This is uncommon, so keep the normal
    # large-file path streaming and use the safe JSON rewrite only here.
    with path.open("rb") as probe:
        tail = b""
        while chunk := probe.read(65536):
            if b'"giskit_sources"' in tail + chunk:
                data = json.loads(path.read_text(encoding="utf-8"))
                data["giskit_sources"] = [source.to_dict() for source in sources]
                path.write_text(
                    json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
                return
            tail = chunk[-32:]

    with path.open("rb") as src:
        if src.read(1) != b"{":
            raise ValueError(f"Not a GeoJSON object: {path}")
        end_pos = _last_non_whitespace(src, os.fstat(src.fileno()).st_size)
        if end_pos == 0:
            raise ValueError(f"Empty GeoJSON object: {path}")
        src.seek(end_pos)
        if src.read(1) != b"}":
            raise ValueError(f"Malformed GeoJSON closing brace: {path}")
        prev_pos = _last_non_whitespace(src, end_pos)
        src.seek(prev_pos)
        needs_comma = src.read(1) != b","

        temp_path = path.with_name(path.name + ".sources.tmp")
        try:
            with temp_path.open("wb") as dst:
                dst.write(b"{")
                src.seek(1)
                remaining = end_pos - 1
                while remaining > 0:
                    chunk = src.read(min(65536, remaining))
                    if not chunk:
                        break
                    dst.write(chunk)
                    remaining -= len(chunk)
                if needs_comma:
                    dst.write(b",")
                dst.write(b'\n  "giskit_sources": ' + encoded + b"\n}\n")
            os.replace(temp_path, path)
        finally:
            if temp_path.exists():
                temp_path.unlink()


def write_gpkg_sources(path: Path, sources: Sequence[SourceAttribution]) -> None:
    """Write or update a standards-compliant aspatial ``_sources`` GeoPackage table."""
    if not sources:
        return
    records = combine_sources(read_gpkg_sources(path), sources) if path.exists() else list(sources)

    with sqlite3.connect(path) as connection:
        connection.execute('DROP TABLE IF EXISTS "_sources"')
        connection.execute(
            """
            CREATE TABLE "_sources" (
                provider TEXT NOT NULL,
                service TEXT NOT NULL,
                layers_json TEXT NOT NULL,
                source_url TEXT,
                attribution TEXT,
                attribution_url TEXT,
                license TEXT,
                license_url TEXT,
                changes TEXT
            )
            """
        )
        connection.executemany(
            """
            INSERT INTO "_sources" (
                provider, service, layers_json, source_url, attribution,
                attribution_url, license, license_url, changes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    source.provider,
                    source.service,
                    json.dumps(source.layers, ensure_ascii=False),
                    source.source_url,
                    source.attribution,
                    source.attribution_url,
                    source.license,
                    source.license_url,
                    source.changes,
                )
                for source in records
            ],
        )
        connection.execute("DELETE FROM gpkg_contents WHERE table_name = '_sources'")
        connection.execute(
            """
            INSERT INTO gpkg_contents (table_name, data_type, identifier, description)
            VALUES ('_sources', 'attributes', '_sources', 'GISKit source attribution')
            """
        )


def read_gpkg_sources(path: Path) -> list[SourceAttribution]:
    """Read source records from a GeoPackage, returning none for older files."""
    if not path.exists():
        return []
    with sqlite3.connect(path) as connection:
        table_exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = '_sources'"
        ).fetchone()
        if not table_exists:
            return []
        rows = connection.execute(
            """
            SELECT provider, service, layers_json, source_url, attribution,
                   attribution_url, license, license_url, changes
            FROM "_sources"
            """
        ).fetchall()

    return [
        SourceAttribution(
            provider=row[0],
            service=row[1],
            layers=tuple(json.loads(row[2])),
            source_url=row[3],
            attribution=row[4],
            attribution_url=row[5],
            license=row[6],
            license_url=row[7],
            changes=row[8] or "",
        )
        for row in rows
    ]


__all__ = [
    "SourceAttribution",
    "combine_sources",
    "format_sources_text",
    "merge_sources",
    "read_gpkg_sources",
    "read_sources_json",
    "with_changes",
    "write_geojson_sources",
    "write_gpkg_sources",
    "write_sources_json",
]
