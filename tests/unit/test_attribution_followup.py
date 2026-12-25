"""Regression tests for attribution append, streaming and source resolution."""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import fiona
import geopandas as gpd
import pytest
from shapely.geometry import Point

from giskit.core.runner import collect_recipe_sources
from giskit.core.sources import (
    SourceAttribution,
    read_gpkg_sources,
    write_geojson_sources,
    write_gpkg_sources,
)


def source(provider, service, layers=(), attribution=None):
    return SourceAttribution(
        provider=provider,
        service=service,
        layers=tuple(layers),
        source_url=f"https://api.{provider}.example",
        attribution=attribution,
        attribution_url="https://docs.3dbag.nl/en/copyright/" if attribution else None,
        license="CC-BY-4.0" if attribution else "CC0-1.0",
    )


def make_gpkg(path):
    gdf = gpd.GeoDataFrame({"name": ["a"]}, geometry=[Point(0, 0)], crs="EPSG:28992")
    gdf.to_file(path, driver="GPKG", layer="bgt_pand")


def test_gpkg_append_preserves_existing_attribution(tmp_path):
    path = tmp_path / "append.gpkg"
    make_gpkg(path)
    old = source("bag3d", "bag3d", ["bag3d_lod22"], "© 3DBAG by tudelft3d and 3DGI")
    new = source("pdok", "bgt", ["bgt_pand"])

    write_gpkg_sources(path, [old])
    write_gpkg_sources(path, [new])

    records = read_gpkg_sources(path)
    assert len(records) == 2
    by_provider = {record.provider: record for record in records}
    assert by_provider["bag3d"].attribution == "© 3DBAG by tudelft3d and 3DGI"
    assert by_provider["pdok"].layers == ("bgt_pand",)
    assert "_sources" in fiona.listlayers(path)
    with fiona.open(path, layer="_sources") as collection:
        assert len(list(collection)) == 2


def test_gpkg_append_merges_same_provider_and_refreshes_changes(tmp_path):
    path = tmp_path / "merge.gpkg"
    make_gpkg(path)
    first = source("bag3d", "bag3d", ["bag3d_lod12"], "© 3DBAG by tudelft3d and 3DGI")
    second = source("bag3d", "bag3d", ["bag3d_lod22"], "© 3DBAG by tudelft3d and 3DGI")

    write_gpkg_sources(path, [first.with_changes("first")])
    write_gpkg_sources(path, [second.with_changes("second")])

    records = read_gpkg_sources(path)
    assert len(records) == 1
    assert records[0].layers == ("bag3d_lod12", "bag3d_lod22")
    assert records[0].changes == "second"


def test_geojson_streaming_preserves_features_and_sources(tmp_path):
    path = tmp_path / "large.geojson"
    features = [
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [i, i]},
            "properties": {"name": "x" * 1000},
        }
        for i in range(1000)
    ]
    document = {"type": "FeatureCollection", "features": features}
    path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    original_size = path.stat().st_size

    write_geojson_sources(
        path,
        [source("bag3d", "bag3d", ["bag3d_lod22"], "© 3DBAG by tudelft3d and 3DGI")],
    )

    result = json.loads(path.read_text(encoding="utf-8"))
    assert result["giskit_sources"][0]["attribution"] == "© 3DBAG by tudelft3d and 3DGI"
    assert len(result["features"]) == 1000
    assert path.stat().st_size > original_size

    # Replacing an existing foreign member remains valid JSON.
    write_geojson_sources(path, [source("pdok", "bgt", ["bgt_pand"])])
    result = json.loads(path.read_text(encoding="utf-8"))
    assert result["giskit_sources"][0]["provider"] == "pdok"


@pytest.mark.asyncio
async def test_collect_recipe_sources_uses_provider_metadata():
    provider = MagicMock()
    provider.get_metadata = AsyncMock(
        return_value={
            "homepage": "https://3dbag.nl",
            "attribution": "© 3DBAG by tudelft3d and 3DGI",
            "attribution_url": "https://docs.3dbag.nl/en/copyright/",
            "license": "CC-BY-4.0",
            "license_url": "https://creativecommons.org/licenses/by/4.0/",
        }
    )
    provider.get_service_info = MagicMock(return_value={"url": "https://api.3dbag.nl"})

    with patch("giskit.core.runner.get_provider", return_value=provider):
        records = await collect_recipe_sources(
            [{"provider": "bag3d", "service": "bag3d", "layers": ["lod22"]}]
        )

    assert len(records) == 1
    assert records[0].provider == "bag3d"
    assert records[0].attribution == "© 3DBAG by tudelft3d and 3DGI"
    assert records[0].layers == ("lod22",)
