from pathlib import Path

import fiona
from fiona.crs import CRS
from shapely.geometry import LineString, mapping

from snow_melt_static.regions import RegionConfig, StaticSources
from snow_melt_static.transport import clip_transport, should_keep_transport


def _tiny_region() -> RegionConfig:
    return RegionConfig(
        id="tiny",
        name="Tiny",
        bounds=(-122.1, 45.1, -122.0, 45.2),
        bounds_crs="EPSG:4326",
        model_crs="EPSG:32610",
        grid_resolution_m=30,
        sources=StaticSources(dem="dem", canopy="canopy", transport="transport"),
    )


def test_transport_filter_rules() -> None:
    assert should_keep_transport({"highway": "path"})
    assert should_keep_transport({"highway": "track"})
    assert should_keep_transport({"highway": "service"})
    assert should_keep_transport({"highway": "unclassified"})
    assert should_keep_transport({"highway": "residential", "name": "Forest Road 42"})
    assert not should_keep_transport({"highway": "residential"})
    assert not should_keep_transport({"building": "yes"})


def test_clip_transport_writes_gpkg_and_preview(tmp_path: Path) -> None:
    source = tmp_path / "transport_fixture.geojson"
    schema = {
        "geometry": "LineString",
        "properties": {
            "highway": "str",
            "name": "str",
            "surface": "str",
            "tracktype": "str",
        },
    }
    with fiona.open(
        source,
        "w",
        driver="GeoJSON",
        crs=CRS.from_epsg(4326),
        schema=schema,
    ) as collection:
        for highway, name in (
            ("path", None),
            ("track", None),
            ("service", None),
            ("unclassified", None),
            ("residential", "Named Road"),
            ("residential", None),
        ):
            collection.write(
                {
                    "geometry": mapping(LineString([(-122.08, 45.12), (-122.02, 45.18)])),
                    "properties": {
                        "highway": highway,
                        "name": name,
                        "surface": None,
                        "tracktype": None,
                    },
                }
            )

    gpkg, preview, count = clip_transport(
        source,
        tmp_path / "transport.gpkg",
        tmp_path / "transport_preview.geojson",
        _tiny_region(),
    )

    assert gpkg.exists()
    assert preview.exists()
    assert count == 5
