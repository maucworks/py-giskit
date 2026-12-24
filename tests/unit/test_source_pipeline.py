"""Tests for source attribution flowing through runner and output formats."""

import json
import sqlite3
from unittest.mock import AsyncMock, MagicMock, patch

import geopandas as gpd
import pytest
from shapely.geometry import Point

from giskit.core.output import OutputManager
from giskit.core.recipe import Dataset, Location, LocationType, Output, OutputFormat, Recipe
from giskit.core.runner import RecipeRunner
from giskit.core.sources import SourceAttribution, read_gpkg_sources, read_sources_json

BAG3D_SOURCE = SourceAttribution(
    provider="bag3d",
    service="bag3d",
    layers=("bag3d_lod22",),
    source_url="https://api.3dbag.nl",
    attribution="© 3DBAG by tudelft3d and 3DGI",
    attribution_url="https://docs.3dbag.nl/en/copyright/",
    license="CC-BY-4.0",
    license_url="https://creativecommons.org/licenses/by/4.0/",
)


def make_recipe(tmp_path, format_value=OutputFormat.GPKG, suffix="output.gpkg"):
    return Recipe(
        name="Source test",
        description="Test",
        location=Location(
            type=LocationType.BBOX,
            value=[4.8, 52.3, 4.9, 52.4],
            crs="EPSG:4326",
            radius=None,
        ),
        datasets=[Dataset(provider="bag3d", service="bag3d", layers=["lod22"])],
        output=Output(
            path=tmp_path / suffix,
            format=format_value,
            crs="EPSG:28992",
            overwrite=True,
            layer_prefix=None,
            ifc_export=None,
        ),
    )


def sample_layers():
    return {
        "bag3d_lod22": gpd.GeoDataFrame({"name": ["a"]}, geometry=[Point(0, 0)], crs="EPSG:28992")
    }


class TestRunnerSources:
    @pytest.mark.asyncio
    async def test_runner_collects_sources_for_successful_download(self, tmp_path):
        recipe = make_recipe(tmp_path)
        runner = RecipeRunner(recipe, tmp_path)
        provider = MagicMock()
        provider.download_dataset = AsyncMock(
            return_value=gpd.GeoDataFrame(
                {"name": ["x"], "_layer": ["lod22"]}, geometry=[Point(0, 0)], crs="EPSG:28992"
            )
        )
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
            result = await runner.execute()

        assert result is not None
        assert len(runner.sources) == 1
        source = runner.sources[0]
        assert source.provider == "bag3d"
        assert source.service == "bag3d"
        assert source.layers == ("bag3d_lod22",)
        assert source.attribution == "© 3DBAG by tudelft3d and 3DGI"
        assert source.source_url == "https://api.3dbag.nl"

    @pytest.mark.asyncio
    async def test_runner_without_data_has_no_sources(self, tmp_path):
        recipe = make_recipe(tmp_path)
        runner = RecipeRunner(recipe, tmp_path)
        provider = MagicMock()
        provider.download_dataset = AsyncMock(
            return_value=gpd.GeoDataFrame(geometry=[], crs="EPSG:28992")
        )
        provider.get_metadata = AsyncMock(return_value={})
        provider.get_service_info = MagicMock(return_value={})

        with patch("giskit.core.runner.get_provider", return_value=provider):
            result = await runner.execute()

        assert result is None
        assert runner.sources == []


class TestOutputSources:
    def test_gpkg_contains_sources_table(self, tmp_path):
        recipe = make_recipe(tmp_path)
        manager = OutputManager(recipe, tmp_path, sources=[BAG3D_SOURCE])

        output_path = manager.save_layers(sample_layers())

        sources = read_gpkg_sources(output_path)
        assert len(sources) == 1
        assert sources[0].attribution == "© 3DBAG by tudelft3d and 3DGI"
        assert sources[0].layers == ("bag3d_lod22",)
        assert "GeoPackage" in sources[0].changes
        with sqlite3.connect(output_path) as connection:
            registration = connection.execute(
                "SELECT data_type FROM gpkg_contents WHERE table_name = '_sources'"
            ).fetchone()
        assert registration == ("attributes",)

    def test_geojson_contains_sources_member(self, tmp_path):
        recipe = make_recipe(tmp_path, format_value=OutputFormat.GEOJSON, suffix="output.geojson")
        manager = OutputManager(recipe, tmp_path, sources=[BAG3D_SOURCE])

        output_path = manager.save_layers(sample_layers())

        data = json.loads(output_path.read_text(encoding="utf-8"))
        assert data["giskit_sources"][0]["attribution"] == "© 3DBAG by tudelft3d and 3DGI"
        assert data["giskit_sources"][0]["license"] == "CC-BY-4.0"

    def test_shapefile_writes_sources_sidecar(self, tmp_path):
        recipe = make_recipe(tmp_path, format_value=OutputFormat.SHAPEFILE, suffix="output.shp")
        manager = OutputManager(recipe, tmp_path, sources=[BAG3D_SOURCE])

        output_path = manager.save_layers(sample_layers())

        sidecar = read_sources_json(tmp_path / "output.shp.sources.json")
        assert output_path.exists()
        assert sidecar[0].attribution_url == "https://docs.3dbag.nl/en/copyright/"

    def test_no_sources_keeps_existing_behavior(self, tmp_path):
        recipe = make_recipe(tmp_path)
        manager = OutputManager(recipe, tmp_path)

        output_path = manager.save_layers(sample_layers())

        assert read_gpkg_sources(output_path) == []
