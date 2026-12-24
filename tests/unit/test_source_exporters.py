"""Readback tests for source attribution in IFC, GLB, and OBJ artifacts."""

import zipfile

import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import Point

from giskit.core.sources import SourceAttribution, write_gpkg_sources

BAG3D_SOURCE = SourceAttribution(
    provider="bag3d",
    service="bag3d",
    layers=("bag3d_lod22",),
    source_url="https://api.3dbag.nl",
    attribution="© 3DBAG by tudelft3d and 3DGI",
    attribution_url="https://docs.3dbag.nl/en/copyright/",
    license="CC-BY-4.0",
    license_url="https://creativecommons.org/licenses/by/4.0/",
    changes="Downloaded and reprojected; converted to IFC by PyGISKit",
)

pytest.importorskip("ifcopenshell")
pytest.importorskip("pygltflib")


def make_gpkg_with_sources(tmp_path):
    path = tmp_path / "input.gpkg"
    gdf = gpd.GeoDataFrame({"name": ["a"]}, geometry=[Point(0, 0)], crs="EPSG:28992")
    gdf.to_file(path, driver="GPKG", layer="_metadata")
    write_gpkg_sources(path, [BAG3D_SOURCE])
    return path


def test_ifc_project_description_contains_attribution(tmp_path):
    import ifcopenshell

    from giskit.exporters.ifc import IFCExporter

    gpkg_path = make_gpkg_with_sources(tmp_path)
    ifc_path = tmp_path / "output.ifc"

    exporter = IFCExporter()
    exporter.export(db_path=gpkg_path, output_path=ifc_path, layers=[])

    ifc_file = ifcopenshell.open(str(ifc_path))
    projects = ifc_file.by_type("IfcProject")
    assert projects
    description = projects[0].Description
    assert "© 3DBAG by tudelft3d and 3DGI" in description
    assert "https://docs.3dbag.nl/en/copyright/" in description
    assert "CC-BY-4.0" in description


def test_glb_asset_contains_attribution(tmp_path):
    import pygltflib

    from giskit.exporters.glb_exporter import GLBExporter

    meshes = [
        {
            "vertices": np.array(
                [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float32
            ),
            "indices": np.array([0, 1, 2], dtype=np.uint32),
            "material_id": "mat_test",
            "name": "triangle",
        }
    ]
    exporter = GLBExporter()
    gltf = exporter._build_gltf(
        meshes,
        {"mat_test": {"color": (1.0, 0.0, 0.0, 1.0)}},
        sources=[BAG3D_SOURCE],
        copyright_text="© 3DBAG by tudelft3d and 3DGI",
    )

    glb_path = tmp_path / "output.glb"
    exporter._save_gltf(gltf, glb_path)

    loaded = pygltflib.GLTF2().load(str(glb_path))
    assert "© 3DBAG by tudelft3d and 3DGI" in loaded.asset.copyright
    assert loaded.asset.extras["giskit_sources"][0]["license"] == "CC-BY-4.0"


def test_obj_zip_contains_sources(tmp_path):
    from giskit.exporters.obj_zip_exporter import OBJZipExporter

    layers_data = {
        "bag3d_lod22": [
            {
                "vertices": np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]),
                "indices": np.array([0, 1, 2]),
                "material_id": "mat_test",
                "color": (1.0, 0.0, 0.0, 1.0),
            }
        ]
    }
    zip_path = tmp_path / "output_obj.zip"

    OBJZipExporter()._build_obj_zip(
        layers_data,
        zip_path,
        sources=[BAG3D_SOURCE],
        description_text="© 3DBAG by tudelft3d and 3DGI\nhttps://docs.3dbag.nl/en/copyright/",
    )

    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        assert "README.txt" in names
        manifest_text = zf.read("manifest.json").decode("utf-8")
        readme_text = zf.read("README.txt").decode("utf-8")
        obj_text = zf.read("bag3d_lod22.obj").decode("utf-8")
        mtl_text = zf.read("bag3d_lod22.mtl").decode("utf-8")

    assert "© 3DBAG by tudelft3d and 3DGI" in manifest_text
    assert "© 3DBAG by tudelft3d and 3DGI" in readme_text
    assert "# © 3DBAG by tudelft3d and 3DGI" in obj_text
    assert "# © 3DBAG by tudelft3d and 3DGI" in mtl_text
