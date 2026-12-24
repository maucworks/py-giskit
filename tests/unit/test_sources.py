"""Tests for source attribution metadata and serializers."""

import json
import sqlite3

import pytest

from giskit.core.sources import (
    SourceAttribution,
    format_sources_text,
    merge_sources,
    read_gpkg_sources,
    read_sources_json,
    with_changes,
    write_gpkg_sources,
    write_sources_json,
)
from giskit.providers.base import get_provider


@pytest.fixture
def bag3d_source() -> SourceAttribution:
    return SourceAttribution(
        provider="bag3d",
        service="bag3d",
        layers=("bag3d_lod22",),
        source_url="https://api.3dbag.nl",
        attribution="© 3DBAG by tudelft3d and 3DGI",
        attribution_url="https://docs.3dbag.nl/en/copyright/",
        license="CC-BY-4.0",
        license_url="https://creativecommons.org/licenses/by/4.0/",
    )


def test_source_from_metadata_allows_service_override():
    source = SourceAttribution.from_metadata(
        provider="example",
        service="service",
        metadata={
            "homepage": "https://example.nl",
            "attribution": "Provider credit",
            "license": "CC-BY-4.0",
        },
        service_info={
            "url": "https://api.example.nl/service",
            "attribution": "Service credit",
        },
        layers=["one", "two", "one"],
    )

    assert source.layers == ("one", "two")
    assert source.source_url == "https://api.example.nl/service"
    assert source.attribution == "Service credit"
    assert source.license == "CC-BY-4.0"


def test_merge_sources_combines_only_identical_records(bag3d_source):
    merged = merge_sources(
        [
            bag3d_source,
            bag3d_source.with_layers(["bag3d_lod13", "bag3d_lod22"]),
            bag3d_source.with_changes("converted"),
        ]
    )

    assert len(merged) == 2
    assert merged[0].layers == ("bag3d_lod22", "bag3d_lod13")


def test_sources_json_round_trip(tmp_path, bag3d_source):
    path = tmp_path / "sources.json"
    source = bag3d_source.with_changes("Reprojected and converted by PyGISKit")

    write_sources_json(path, [source])

    assert read_sources_json(path) == [source]
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["giskit_sources_version"] == 1
    assert payload["sources"][0]["attribution"] == "© 3DBAG by tudelft3d and 3DGI"


def test_gpkg_sources_round_trip_and_idempotency(tmp_path, bag3d_source):
    path = tmp_path / "output.gpkg"
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            CREATE TABLE gpkg_contents (
                table_name TEXT PRIMARY KEY,
                data_type TEXT NOT NULL,
                identifier TEXT UNIQUE,
                description TEXT
            )
            """
        )
    source = bag3d_source.with_changes("Converted to GeoPackage by PyGISKit")

    write_gpkg_sources(path, [source])
    write_gpkg_sources(path, [source])

    assert read_gpkg_sources(path) == [source]
    with sqlite3.connect(path) as connection:
        assert connection.execute('SELECT COUNT(*) FROM "_sources"').fetchone()[0] == 1
        registration = connection.execute(
            "SELECT data_type FROM gpkg_contents WHERE table_name = '_sources'"
        ).fetchone()
    assert registration == ("attributes",)


def test_read_gpkg_sources_supports_older_files(tmp_path):
    path = tmp_path / "old.gpkg"
    sqlite3.connect(path).close()

    assert read_gpkg_sources(path) == []


def test_format_sources_text_contains_required_credit(bag3d_source):
    text = format_sources_text(with_changes([bag3d_source], "Converted to GLB by PyGISKit"))

    assert "© 3DBAG by tudelft3d and 3DGI" in text
    assert "https://docs.3dbag.nl/en/copyright/" in text
    assert "CC-BY-4.0" in text
    assert "Changes: Converted to GLB by PyGISKit" in text


@pytest.mark.asyncio
async def test_bag3d_provider_exposes_required_attribution():
    provider = get_provider("bag3d")

    metadata = await provider.get_metadata()
    service = provider.get_service_info("bag3d")

    assert metadata["attribution"] == "© 3DBAG by tudelft3d and 3DGI"
    assert metadata["attribution_url"] == "https://docs.3dbag.nl/en/copyright/"
    assert metadata["license"] == "CC-BY-4.0"
    assert metadata["license_url"] == "https://creativecommons.org/licenses/by/4.0/"
    assert service["url"] == "https://api.3dbag.nl"
