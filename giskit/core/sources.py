"""Source attribution metadata and output serializers."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Iterable, Sequence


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


def write_geojson_sources(path: Path, sources: Sequence[SourceAttribution]) -> None:
    """Embed source records as a GeoJSON foreign member."""
    if not sources:
        return
    data = json.loads(path.read_text(encoding="utf-8"))
    data["giskit_sources"] = [source.to_dict() for source in sources]
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_gpkg_sources(path: Path, sources: Sequence[SourceAttribution]) -> None:
    """Write a standards-compliant aspatial ``_sources`` GeoPackage table."""
    if not sources:
        return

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
                for source in sources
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
    "format_sources_text",
    "merge_sources",
    "read_gpkg_sources",
    "read_sources_json",
    "with_changes",
    "write_geojson_sources",
    "write_gpkg_sources",
    "write_sources_json",
]
