"""Output management for saving data in various formats."""

import logging
import tempfile
from pathlib import Path
from typing import Callable, Optional, Sequence

import geopandas as gpd

from giskit.core.raster import RasterResult
from giskit.core.recipe import Recipe
from giskit.core.sources import (
    SourceAttribution,
    merge_sources,
    write_geojson_sources,
    write_gpkg_sources,
    write_sources_json,
)
from giskit.core.sources import (
    with_changes as apply_source_changes,
)

logger = logging.getLogger(__name__)


class OutputManager:
    """Manages output file saving and format conversion.

    The OutputManager handles all file I/O operations including:
    - Saving layers to various GIS formats (GPKG, GeoJSON, SHP, FGB)
    - Exporting to 3D formats (IFC, GLB, OBJ)
    - Handling auto-exports for configured formats
    - Cleaning up temporary files

    This separates output concerns from recipe execution and CLI presentation.
    """

    def __init__(
        self,
        recipe: Recipe,
        recipe_dir: Path,
        sources: Optional[Sequence[SourceAttribution]] = None,
    ):
        """Initialize the OutputManager.

        Args:
            recipe: Recipe with output configuration
            recipe_dir: Directory containing recipe file (for resolving relative paths)
            sources: Attribution records to embed in written artifacts
        """
        self.recipe = recipe
        self.recipe_dir = recipe_dir
        self.sources = merge_sources(sources or [])

    def _sources_for(self, changes: str) -> Optional[list[SourceAttribution]]:
        """Return source records annotated for one output artifact."""
        if not self.sources:
            return None
        return apply_source_changes(self.sources, changes)

    def _change_text(self, artifact: str) -> str:
        return (
            f"Downloaded and reprojected to {self.recipe.output.crs}; "
            f"converted to {artifact} by PyGISKit"
        )

    def _resolve_path(self, path: Path) -> Path:
        """Resolve an export path relative to the recipe directory."""
        path = Path(path)
        return path if path.is_absolute() else self.recipe_dir / path

    def save_layers(
        self,
        layers: dict[str, gpd.GeoDataFrame],
        progress_callback: Optional[Callable[[str, str], None]] = None,
        raster_layers: Optional[dict[str, RasterResult]] = None,
    ) -> Path:
        """Save layers to output file in the configured format.

        Args:
            layers: Dictionary mapping layer names to GeoDataFrames
            progress_callback: Optional callback(message: str, level: str) for status updates
                             level can be "info", "success", "warning", "error"
            raster_layers: Optional raster layers to embed as textured ground planes in GLB
                          exports (passed through to _auto_export_ifc / _auto_export_glb).

        Returns:
            Path to the saved output file

        Raises:
            ValueError: If output format is unsupported
            ImportError: If required dependencies are missing
        """
        # Resolve output path
        output_path = self.recipe.output.path
        if not output_path.is_absolute():
            output_path = self.recipe_dir / output_path

        # Ensure parent directory exists
        output_path.parent.mkdir(parents=True, exist_ok=True)

        output_format = self.recipe.output.format.value

        if progress_callback:
            progress_callback(f"Saving to {output_path}...", "info")

        if output_format == "gpkg":
            self._save_gpkg(layers, output_path, progress_callback, raster_layers=raster_layers)
        elif output_format in ("geojson", "shp", "fgb"):
            self._save_single_layer_format(layers, output_path, output_format, progress_callback)
        elif output_format == "ifc":
            self._save_ifc(layers, output_path, progress_callback)
        elif output_format == "glb":
            self._save_glb(layers, output_path, progress_callback, raster_layers=raster_layers)
        else:
            raise ValueError(f"Unsupported output format: {output_format}")

        return output_path

    def save_raster_layers(
        self,
        raster_layers: dict[str, RasterResult],
        progress_callback: Optional[Callable[[str, str], None]] = None,
    ) -> list[Path]:
        """Save raster layers to GeoTIFF and JPEG files.

        For each :class:`~giskit.core.raster.RasterResult`, two files are written:

        - ``{output_stem}_{layer_name}.tif``  — GeoTIFF with full georeferencing
        - ``{output_stem}_{layer_name}.jpg``  — JPEG for quick visual inspection

        The GeoTIFF uses the bbox in RD New (EPSG:28992) for its geotransform so
        it can be opened directly in QGIS, ArcGIS, or any GDAL-based tool.

        Args:
            raster_layers: Mapping of layer name → RasterResult.
            progress_callback: Optional callback(message, level) where level is
                               "info", "success", "warning", or "error".

        Returns:
            List of Paths to the files that were written (both .tif and .jpg per layer).

        Raises:
            ImportError: If rasterio or Pillow are not installed.
        """
        try:
            import rasterio
            from rasterio.transform import from_bounds
        except ImportError as e:
            raise ImportError(
                "Saving GeoTIFF requires rasterio. Install with: pip install rasterio"
            ) from e

        import numpy as np

        # Resolve base output path (strip extension — we'll use stem + layer + new ext)
        output_path = self.recipe.output.path
        if not output_path.is_absolute():
            output_path = self.recipe_dir / output_path
        output_path.parent.mkdir(parents=True, exist_ok=True)
        stem = output_path.stem

        written: list[Path] = []

        for layer_name, raster in raster_layers.items():
            img = raster.image
            minx, miny, maxx, maxy = raster.bbox_rd
            crs_str = raster.source_crs

            width, height = img.size

            # ---- GeoTIFF ------------------------------------------------
            tif_path = output_path.parent / f"{stem}_{layer_name}.tif"
            transform = from_bounds(minx, miny, maxx, maxy, width, height)

            # Convert PIL RGB image to numpy array (H, W, 3)
            arr = np.array(img)

            with rasterio.open(
                str(tif_path),
                "w",
                driver="GTiff",
                height=height,
                width=width,
                count=3,
                dtype=arr.dtype,
                crs=crs_str,
                transform=transform,
                compress="lzw",
            ) as dst:
                # rasterio expects (bands, rows, cols)
                dst.write(arr[:, :, 0], 1)
                dst.write(arr[:, :, 1], 2)
                dst.write(arr[:, :, 2], 3)

            written.append(tif_path)
            if progress_callback:
                size_mb = tif_path.stat().st_size / (1024 * 1024)
                progress_callback(f"Saved GeoTIFF: {tif_path.name} ({size_mb:.1f} MB)", "success")

            # ---- JPEG ---------------------------------------------------
            jpg_path = output_path.parent / f"{stem}_{layer_name}.jpg"
            # Ensure RGB before saving as JPEG (no alpha)
            rgb_img = img.convert("RGB")
            rgb_img.save(str(jpg_path), format="JPEG", quality=95, optimize=True)

            written.append(jpg_path)
            if progress_callback:
                size_mb = jpg_path.stat().st_size / (1024 * 1024)
                progress_callback(f"Saved JPEG:    {jpg_path.name} ({size_mb:.1f} MB)", "success")

            logger.info("Raster layer '%s' saved: %s + %s", layer_name, tif_path, jpg_path)

        if self.sources and written:
            write_sources_json(
                output_path.parent / f"{stem}.sources.json",
                apply_source_changes(
                    self.sources,
                    "Downloaded raster data saved as GeoTIFF and JPEG by PyGISKit",
                ),
            )

        return written

    def _save_gpkg(
        self,
        layers: dict[str, gpd.GeoDataFrame],
        output_path: Path,
        progress_callback: Optional[Callable[[str, str], None]] = None,
        raster_layers: Optional[dict[str, RasterResult]] = None,
    ) -> None:
        """Save layers to GeoPackage format.

        Args:
            layers: Dictionary mapping layer names to GeoDataFrames
            output_path: Path to save the GeoPackage
            progress_callback: Optional callback for status updates
            raster_layers: Optional raster layers to embed in GLB auto-export
        """
        total_features = 0

        for layer_name, gdf in layers.items():
            # Remove internal columns before saving
            save_gdf = self._clean_internal_columns(gdf)
            save_gdf.to_file(output_path, driver="GPKG", layer=layer_name)
            total_features += len(save_gdf)

        # Write raster layers as GeoPackage raster tiles (OGC GPKG extension).
        # Each RasterResult becomes a named raster table inside the same .gpkg file,
        # readable by QGIS, GDAL, and ArcGIS Pro without extra files.
        if raster_layers:
            self._save_rasters_to_gpkg(raster_layers, output_path, progress_callback)
        if self.sources and output_path.exists():
            write_gpkg_sources(
                output_path, apply_source_changes(self.sources, self._change_text("GeoPackage"))
            )
        if progress_callback:
            progress_callback(
                f"Successfully saved {total_features} features in {len(layers)} layers to {output_path}",
                "success",
            )

        # Handle auto-exports
        if self.recipe.output.ifc_export:
            self._auto_export_ifc(output_path, progress_callback, raster_layers=raster_layers)

    def _save_single_layer_format(
        self,
        layers: dict[str, gpd.GeoDataFrame],
        output_path: Path,
        format_name: str,
        progress_callback: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        """Save layers to a single-layer format (GeoJSON, SHP, FGB).

        Args:
            layers: Dictionary mapping layer names to GeoDataFrames
            output_path: Path to save the file
            format_name: Format name ("geojson", "shp", or "fgb")
            progress_callback: Optional callback for status updates
        """
        # Combine all layers into one
        combined = gpd.GeoDataFrame(gpd.pd.concat(layers.values(), ignore_index=True))

        driver_map = {
            "geojson": "GeoJSON",
            "shp": "ESRI Shapefile",
            "fgb": "FlatGeobuf",
        }

        driver = driver_map.get(format_name)
        if not driver:
            raise ValueError(f"Unknown single-layer format: {format_name}")

        combined.to_file(output_path, driver=driver)

        if self.sources:
            artifact = {"geojson": "GeoJSON", "shp": "Shapefile", "fgb": "FlatGeobuf"}[format_name]
            artifact_sources = apply_source_changes(self.sources, self._change_text(artifact))
            if format_name == "geojson":
                write_geojson_sources(output_path, artifact_sources)
            else:
                write_sources_json(Path(str(output_path) + ".sources.json"), artifact_sources)

        if progress_callback:
            progress_callback(
                f"Successfully saved {len(combined)} features to {output_path}", "success"
            )

    def _save_ifc(
        self,
        layers: dict[str, gpd.GeoDataFrame],
        output_path: Path,
        progress_callback: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        """Save layers directly to IFC format.

        Args:
            layers: Dictionary mapping layer names to GeoDataFrames
            output_path: Path to save the IFC file
            progress_callback: Optional callback for status updates

        Raises:
            ImportError: If ifcopenshell is not installed
        """
        try:
            from giskit.exporters.ifc import IFCExporter
        except ImportError as e:
            if progress_callback:
                progress_callback("IFC export requires ifcopenshell", "error")
                progress_callback("Install with: pip install giskit[ifc]", "info")
            raise ImportError("ifcopenshell not installed") from e

        # Save to temporary GPKG first
        with tempfile.NamedTemporaryFile(suffix=".gpkg", delete=False) as tmp:
            tmp_path = Path(tmp.name)

        # Delete the temp file so geopandas can create it fresh
        tmp_path.unlink()

        try:
            total_features = 0
            for layer_name, gdf in layers.items():
                save_gdf = self._clean_internal_columns(gdf)
                save_gdf.to_file(tmp_path, driver="GPKG", layer=layer_name)
                total_features += len(save_gdf)

            if self.sources:
                write_gpkg_sources(
                    tmp_path,
                    apply_source_changes(self.sources, self._change_text("GeoPackage")),
                )

            if progress_callback:
                progress_callback(f"Converting {total_features} features to IFC format...", "info")

            # Determine IFC versions to export
            ifc_versions: list[str] = []
            if self.recipe.output.ifc_export and self.recipe.output.ifc_export.ifc_versions:
                ifc_versions = self.recipe.output.ifc_export.ifc_versions
            else:
                ifc_versions = [
                    self.recipe.output.ifc_export.ifc_version
                    if self.recipe.output.ifc_export
                    else "IFC4X3_ADD2"
                ]

            # Export each IFC version
            for ifc_version in ifc_versions:
                # Determine output path for this version
                if len(ifc_versions) > 1:
                    # Multiple versions: output_IFC4X3_ADD2.ifc
                    versioned_path = output_path.with_stem(f"{output_path.stem}_{ifc_version}")
                else:
                    versioned_path = output_path

                if progress_callback:
                    progress_callback(f"Exporting to {ifc_version}...", "info")

                exporter = IFCExporter(
                    ifc_version=ifc_version,
                    author="GISKit",
                    organization="A190",
                    color_overrides=self.recipe.output.ifc_export.layer_colors
                    if self.recipe.output.ifc_export
                    else None,
                )

                site_name = (
                    self.recipe.output.ifc_export.site_name
                    if self.recipe.output.ifc_export and self.recipe.output.ifc_export.site_name
                    else "Site"
                )

                exporter.export(
                    db_path=tmp_path,
                    output_path=versioned_path,
                    layers=None,
                    normalize_z=self.recipe.output.ifc_export.normalize_z
                    if self.recipe.output.ifc_export
                    else True,
                    site_name=site_name,
                    sources=self._sources_for(self._change_text("IFC")),
                )

                if versioned_path.exists():
                    size_mb = versioned_path.stat().st_size / (1024 * 1024)
                    if progress_callback:
                        progress_callback(
                            f"Exported to {versioned_path} ({size_mb:.1f} MB)", "success"
                        )

            if progress_callback:
                progress_callback(f"Successfully exported {total_features} features", "success")

        finally:
            # Clean up temp file
            if tmp_path.exists():
                tmp_path.unlink()

    def _save_glb(
        self,
        layers: dict[str, gpd.GeoDataFrame],
        output_path: Path,
        progress_callback: Optional[Callable[[str, str], None]] = None,
        raster_layers: Optional[dict[str, RasterResult]] = None,
    ) -> None:
        """Save layers to GLB format (via IFC intermediate).

        Args:
            layers: Dictionary mapping layer names to GeoDataFrames
            output_path: Path to save the GLB file
            progress_callback: Optional callback for status updates
            raster_layers: Optional raster layers to embed as textured ground planes

        Raises:
            ImportError: If required dependencies are missing
        """
        try:
            from giskit.exporters.glb_exporter import GLBExporter
            from giskit.exporters.ifc import IFCExporter
        except ImportError as e:
            if progress_callback:
                progress_callback("GLB export requires ifcopenshell and pygltflib", "error")
                progress_callback("Install with: pip install giskit[ifc]", "info")
            raise ImportError("Required dependencies not installed") from e

        # Create temporary GPKG and IFC files
        with tempfile.NamedTemporaryFile(suffix=".gpkg", delete=False) as tmp_gpkg:
            tmp_gpkg_path = Path(tmp_gpkg.name)
        with tempfile.NamedTemporaryFile(suffix=".ifc", delete=False) as tmp_ifc:
            tmp_ifc_path = Path(tmp_ifc.name)

        # Delete temp files so geopandas can create them fresh
        tmp_gpkg_path.unlink()
        tmp_ifc_path.unlink()

        try:
            # Save to GPKG
            total_features = 0
            for layer_name, gdf in layers.items():
                save_gdf = self._clean_internal_columns(gdf)
                save_gdf.to_file(tmp_gpkg_path, driver="GPKG", layer=layer_name)
                total_features += len(save_gdf)

            if self.sources:
                write_gpkg_sources(
                    tmp_gpkg_path,
                    apply_source_changes(self.sources, self._change_text("GeoPackage")),
                )

            if progress_callback:
                progress_callback(f"Converting {total_features} features to IFC...", "info")

            # Export to IFC
            ifc_exporter = IFCExporter(
                ifc_version=self.recipe.output.ifc_export.ifc_version
                if self.recipe.output.ifc_export
                else "IFC4X3_ADD2",
                author="GISKit",
                organization="A190",
                color_overrides=self.recipe.output.ifc_export.layer_colors
                if self.recipe.output.ifc_export
                else None,
            )

            site_name = (
                self.recipe.output.ifc_export.site_name
                if self.recipe.output.ifc_export and self.recipe.output.ifc_export.site_name
                else "Site"
            )

            ifc_exporter.export(
                db_path=tmp_gpkg_path,
                output_path=tmp_ifc_path,
                layers=None,
                normalize_z=self.recipe.output.ifc_export.normalize_z
                if self.recipe.output.ifc_export
                else True,
                site_name=site_name,
                sources=self._sources_for(self._change_text("IFC")),
            )

            if progress_callback:
                progress_callback("Converting IFC to GLB...", "info")

            # Convert to GLB
            glb_exporter = GLBExporter()
            if not glb_exporter.is_available():
                if progress_callback:
                    progress_callback("GLB export skipped: IfcConvert not found", "warning")
                    progress_callback("Install with: pip install ifcopenshell", "info")
                raise ImportError("IfcConvert not available")

            glb_exporter.ifc_to_glb(
                ifc_path=tmp_ifc_path,
                glb_path=output_path,
                use_world_coords=self.recipe.output.ifc_export.glb_use_world_coords
                if self.recipe.output.ifc_export
                else True,
                center_model=self.recipe.output.ifc_export.glb_center_model
                if self.recipe.output.ifc_export
                else False,
                compress=self.recipe.output.ifc_export.glb_compress
                if self.recipe.output.ifc_export
                else True,
                sources=self._sources_for(self._change_text("IFC and GLB")),
            )

            # Embed raster layers as textured ground planes
            if raster_layers and output_path.exists():
                if progress_callback:
                    progress_callback(
                        f"Embedding {len(raster_layers)} raster layer(s) as ground planes...",
                        "info",
                    )
                glb_exporter.add_raster_planes_to_glb(
                    glb_path=output_path,
                    raster_layers=raster_layers,
                    ref_x=ifc_exporter.ref_x,
                    ref_y=ifc_exporter.ref_y,
                )

            if output_path.exists():
                size_mb = output_path.stat().st_size / (1024 * 1024)
                if progress_callback:
                    progress_callback(
                        f"Successfully exported {total_features} features to {output_path} ({size_mb:.1f} MB)",
                        "success",
                    )

        finally:
            # Clean up temp files
            if tmp_gpkg_path.exists():
                tmp_gpkg_path.unlink()
            if tmp_ifc_path.exists():
                tmp_ifc_path.unlink()

    def _auto_export_ifc(
        self,
        gpkg_path: Path,
        progress_callback: Optional[Callable[[str, str], None]] = None,
        raster_layers: Optional[dict[str, RasterResult]] = None,
    ) -> None:
        """Auto-export GPKG to IFC if configured.

        Args:
            gpkg_path: Path to the GeoPackage file
            progress_callback: Optional callback for status updates
            raster_layers: Optional raster layers to embed as textured planes in GLB
        """
        if not self.recipe.output.ifc_export:
            return

        ifc_path = self._resolve_path(self.recipe.output.ifc_export.path)
        if progress_callback:
            progress_callback(f"Auto-exporting to IFC: {ifc_path}", "info")

        try:
            from giskit.exporters.ifc import IFCExporter

            # Create exporter with color overrides
            exporter = IFCExporter(
                ifc_version=self.recipe.output.ifc_export.ifc_version,
                author="GISKit",
                organization="A190",
                color_overrides=self.recipe.output.ifc_export.layer_colors,
            )

            # Determine site name
            site_name = self.recipe.output.ifc_export.site_name
            if site_name is None and self.recipe.location.type.value == "address":
                if isinstance(self.recipe.location.value, str):
                    site_name = self.recipe.location.value
            if site_name is None:
                site_name = "Site"

            # Export
            exporter.export(
                db_path=gpkg_path,
                output_path=ifc_path,
                layers=None,
                normalize_z=self.recipe.output.ifc_export.normalize_z,
                site_name=site_name,
                sources=self._sources_for(self._change_text("IFC")),
            )

            # Show file size
            if ifc_path.exists():
                size_mb = ifc_path.stat().st_size / (1024 * 1024)
                if progress_callback:
                    progress_callback(
                        f"IFC export complete: {self.recipe.output.ifc_export.path} ({size_mb:.1f} MB)",
                        "success",
                    )

            # Auto-export to GLB if configured
            if self.recipe.output.ifc_export.glb_path:
                self._auto_export_glb(
                    progress_callback,
                    raster_layers=raster_layers,
                    ref_x=exporter.ref_x,
                    ref_y=exporter.ref_y,
                )

            # Auto-export to OBJ ZIP if configured
            if self.recipe.output.ifc_export.obj_zip_path:
                self._auto_export_obj(progress_callback)

        except ImportError:
            if progress_callback:
                progress_callback("IFC export skipped: ifcopenshell not installed", "warning")
                progress_callback("Install with: pip install giskit[ifc]", "info")
        except Exception as e:
            logger.error(f"IFC export failed: {e}", exc_info=True)
            if progress_callback:
                progress_callback(f"IFC export failed: {e}", "error")

    def _auto_export_glb(
        self,
        progress_callback: Optional[Callable[[str, str], None]] = None,
        raster_layers: Optional[dict[str, RasterResult]] = None,
        ref_x: float = 0.0,
        ref_y: float = 0.0,
    ) -> None:
        """Auto-export IFC to GLB if configured.

        Args:
            progress_callback: Optional callback for status updates
            raster_layers: Optional raster layers to embed as textured ground planes
            ref_x: Model reference point X in EPSG:28992 (used for raster plane alignment)
            ref_y: Model reference point Y in EPSG:28992 (used for raster plane alignment)
        """
        if not self.recipe.output.ifc_export or not self.recipe.output.ifc_export.glb_path:
            return

        glb_path = self._resolve_path(self.recipe.output.ifc_export.glb_path)
        ifc_path = self._resolve_path(self.recipe.output.ifc_export.path)
        if progress_callback:
            progress_callback(f"Auto-exporting to GLB: {glb_path}", "info")

        try:
            from giskit.exporters.glb_exporter import GLBExporter

            glb_exporter = GLBExporter()
            if not glb_exporter.is_available():
                if progress_callback:
                    progress_callback("GLB export skipped: IfcConvert not found", "warning")
                    progress_callback("Install with: pip install ifcopenshell", "info")
                return

            glb_exporter.ifc_to_glb(
                ifc_path=ifc_path,
                glb_path=glb_path,
                use_world_coords=self.recipe.output.ifc_export.glb_use_world_coords,
                center_model=self.recipe.output.ifc_export.glb_center_model,
                sources=self._sources_for(self._change_text("IFC and GLB")),
            )

            # Embed raster layers as textured ground planes
            if raster_layers and glb_path.exists():
                if progress_callback:
                    progress_callback(
                        f"Embedding {len(raster_layers)} raster layer(s) as ground planes...",
                        "info",
                    )
                glb_exporter.add_raster_planes_to_glb(
                    glb_path=glb_path,
                    raster_layers=raster_layers,
                    ref_x=ref_x,
                    ref_y=ref_y,
                )

            if glb_path.exists():
                glb_mb = glb_path.stat().st_size / (1024 * 1024)
                if progress_callback:
                    progress_callback(
                        f"GLB export complete: {glb_path} ({glb_mb:.1f} MB)",
                        "success",
                    )

        except Exception as e:
            logger.error(f"GLB export failed: {e}", exc_info=True)
            if progress_callback:
                progress_callback(f"GLB export failed: {e}", "error")

    def _auto_export_obj(
        self,
        progress_callback: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        """Auto-export IFC to OBJ ZIP if configured.

        Args:
            progress_callback: Optional callback for status updates
        """
        if not self.recipe.output.ifc_export or not self.recipe.output.ifc_export.obj_zip_path:
            return

        obj_zip_path = self._resolve_path(self.recipe.output.ifc_export.obj_zip_path)
        ifc_path = self._resolve_path(self.recipe.output.ifc_export.path)
        if progress_callback:
            progress_callback(f"Auto-exporting to OBJ ZIP: {obj_zip_path}", "info")

        try:
            from giskit.exporters.obj_zip_exporter import OBJZipExporter

            obj_exporter = OBJZipExporter()
            if not obj_exporter.is_available():
                if progress_callback:
                    progress_callback("OBJ export skipped: ifcopenshell not found", "warning")
                    progress_callback("Install with: pip install ifcopenshell", "info")
                return

            obj_exporter.ifc_to_obj_zip(
                ifc_path=ifc_path,
                output_zip_path=obj_zip_path,
                use_world_coords=True,
                sources=self._sources_for(self._change_text("IFC and OBJ")),
            )

            if obj_zip_path.exists():
                obj_mb = obj_zip_path.stat().st_size / (1024 * 1024)
                if progress_callback:
                    progress_callback(
                        f"OBJ ZIP export complete: {obj_zip_path} ({obj_mb:.1f} MB)",
                        "success",
                    )

        except Exception as e:
            logger.error(f"OBJ export failed: {e}", exc_info=True)
            if progress_callback:
                progress_callback(f"OBJ export failed: {e}", "error")

    def _save_rasters_to_gpkg(
        self,
        raster_layers: dict[str, RasterResult],
        gpkg_path: Path,
        progress_callback: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        """Append raster layers into an existing GeoPackage as raster tile tables.

        Uses GDAL's GPKG driver with ``APPEND_SUBDATASET=YES`` and
        ``RASTER_TABLE=<name>`` so each RasterResult ends up as a named raster
        table inside the same ``.gpkg`` file, alongside the vector layers.
        The result is readable by QGIS, GDAL, and ArcGIS Pro.

        Args:
            raster_layers: Mapping of layer name → RasterResult.
            gpkg_path: Path to the GeoPackage to append into (must already exist).
            progress_callback: Optional callback(message, level).
        """
        try:
            import numpy as np
            import rasterio
            from rasterio.transform import from_bounds
        except ImportError as e:
            raise ImportError(
                "Saving raster layers to GPKG requires rasterio. Install with: pip install rasterio"
            ) from e

        for layer_name, raster in raster_layers.items():
            img = raster.image.convert("RGB")
            arr = np.array(img)
            minx, miny, maxx, maxy = raster.bbox_rd
            width, height = img.size
            transform = from_bounds(minx, miny, maxx, maxy, width, height)

            with rasterio.open(
                str(gpkg_path),
                "w",
                driver="GPKG",
                height=height,
                width=width,
                count=3,
                dtype=arr.dtype,
                crs=raster.source_crs,
                transform=transform,
                RASTER_TABLE=layer_name,
                APPEND_SUBDATASET="YES",
            ) as dst:
                dst.write(arr[:, :, 0], 1)
                dst.write(arr[:, :, 1], 2)
                dst.write(arr[:, :, 2], 3)

            logger.info("Saved raster layer '%s' to GPKG table '%s'", layer_name, layer_name)
            if progress_callback:
                size_mb = gpkg_path.stat().st_size / (1024 * 1024)
                progress_callback(
                    f"Saved raster '{layer_name}' to GPKG ({size_mb:.1f} MB total)", "success"
                )

    @staticmethod
    def _clean_internal_columns(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
        """Remove internal columns before saving and reset index to avoid FID collisions.

        WFS/OGC responses often include a ``fid`` column that conflicts with the
        GPKG auto-generated FID when GeoPandas writes the DataFrame index.  We
        drop any source FID columns and reset the index so GDAL assigns clean,
        sequential FIDs.

        Args:
            gdf: GeoDataFrame to clean

        Returns:
            Cleaned GeoDataFrame (copy) with a clean sequential index
        """
        save_gdf = gdf.copy()
        # Drop internal tracking columns
        internal_cols = ["_provider", "_service", "_layer", "_collection"]
        # Also drop source FID columns that collide with GPKG FID generation
        fid_cols = ["fid", "FID", "ogc_fid", "gml_id"]
        drop_cols = internal_cols + fid_cols
        cols_to_drop = [c for c in drop_cols if c in save_gdf.columns]
        if cols_to_drop:
            save_gdf = save_gdf.drop(columns=cols_to_drop)
        # Reset index so GDAL generates sequential, unique FIDs
        save_gdf = save_gdf.reset_index(drop=True)
        return save_gdf
