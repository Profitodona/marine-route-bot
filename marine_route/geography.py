from functools import lru_cache
from pathlib import Path
import io
import math
import zipfile

import shapefile
import shapely
from shapely.affinity import translate
from shapely.geometry import LineString, Point, Polygon, box, shape
from shapely.strtree import STRtree

from .model import XY
from .ports import DATA


def longitude(x: float) -> float:
    return (x + 180) % 360 - 180


def unwrap(points: tuple[XY, ...]) -> tuple[XY, ...]:
    result = [(longitude(points[0][0]), points[0][1])]
    for x, y in points[1:]:
        previous = result[-1][0]
        result.append((previous + longitude(x - previous), y))
    return tuple(result)


def wrapped_lines(points: tuple[XY, ...], center: float = 0):
    """Split at the map seam, then return lines in [-180, 180] relative to center."""
    if len(points) < 2:
        return
    relative = unwrap(tuple((x - center, y) for x, y in points))
    line = LineString(relative)
    if line.length == 0:
        return
    for part in _split_world(line):
        if part.geom_type == "LineString":
            yield part


def _split_world(geometry):
    west, _, east, _ = geometry.bounds
    for band in range(math.floor((west + 180) / 360), math.floor((east + 180) / 360) + 1):
        clip = box(-180 + 360 * band, -90, 180 + 360 * band, 90)
        geom = (geometry if west > clip.bounds[0] and east < clip.bounds[2]
                else geometry.intersection(clip))
        for part in shapely.get_parts(geom):
            if not part.is_empty:
                yield translate(part, xoff=-360 * band) if band else part


def read_shapes(path: Path):
    with zipfile.ZipFile(path) as archive:
        files = {Path(name).suffix: name for name in archive.namelist()
                 if Path(name).suffix in (".shp", ".shx")}
        with shapefile.Reader(shp=io.BytesIO(archive.read(files[".shp"])),
                              shx=io.BytesIO(archive.read(files[".shx"]))) as reader:
            for record in reader.iterShapes():
                if record.shapeType in (shapefile.POLYGON, shapefile.POLYGONZ):
                    # Rings can be flagged by Shapely if a source polygon is invalid.
                    yield shapely.make_valid(shape(record.__geo_interface__))
                elif record.shapeType in (shapefile.POLYLINE, shapefile.POLYLINEZ):
                    yield shape(record.__geo_interface__)


def polygons(geometry):
    if geometry.geom_type == "Polygon":
        if not geometry.is_empty:
            yield geometry
    elif hasattr(geometry, "geoms"):
        for part in geometry.geoms:
            yield from polygons(part)


class LandMask:
    def __init__(self, land, boundaries=(), open_water=()):
        self.open_water = tuple(open_water)
        self.water_tree = STRtree(self.open_water)
        land_parts = []
        for area in land:
            water = self.water_tree.query(area, predicate="intersects")
            if len(water):
                # Only polygons from a published source can refine the coast.
                area = area.difference(shapely.union_all(self.water_tree.geometries[water]))
            land_parts.extend(polygons(area))
        self.land = tuple(land_parts)
        self.boundaries = tuple(boundaries)
        self.tree = STRtree(self.land)
        shapely.prepare(self.tree.geometries)

    @classmethod
    def load(cls, root: Path = DATA):
        land = (part for name in ("land.zip", "minor.zip")
                for geom in read_shapes(root / name) for part in polygons(geom))
        water_file = root / "canal_water.geojson"
        water = ()
        if water_file.is_file():
            water = tuple(polygons(shapely.from_geojson(water_file.read_text(encoding="utf-8"))))
        return cls(land, read_shapes(root / "boundaries.zip"), water)

    def _blocked(self, geometry) -> bool:
        hits = self.tree.query(geometry)
        return bool(len(hits) and shapely.intersects(self.tree.geometries[hits], geometry).any())

    def wet(self, point: XY) -> bool:
        x, y = point
        return abs(y) <= 90 and not self._blocked(Point(longitude(x), y))

    def clear(self, points: tuple[XY, ...]) -> bool:
        if len(points) < 2 or any(abs(y) > 90 for _, y in points):
            return False
        lines = list(wrapped_lines(points))
        return bool(lines) and all(not self._blocked(line) for line in lines)

    def clear_area(self, points: tuple[XY, ...]) -> bool:
        if len(points) < 3 or any(abs(y) > 90 for _, y in points):
            return False
        area = Polygon(unwrap(points))
        return area.is_valid and not area.is_empty and all(
            not self._blocked(part) for part in _split_world(area))


@lru_cache(maxsize=1)
def land_mask() -> LandMask:
    return LandMask.load()
