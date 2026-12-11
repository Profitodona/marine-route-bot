"""Extract mapped water areas for canal coverage from Geofabrik OSM PBF files.

Requires optional pyosmium: python -m pip install osmium
"""

import argparse
from collections import defaultdict
import json
import math
from pathlib import Path

import osmium
import shapely
from shapely.geometry import GeometryCollection, Point, box
from shapely.strtree import STRtree


REGIONS = {
    "suez": box(32.23, 29.88, 32.64, 31.32),
    "panama": box(-80.02, 8.86, -79.50, 9.44),
}


class WaterAreas(osmium.SimpleHandler):
    def __init__(self, bounds):
        super().__init__()
        self.bounds = bounds
        self.factory = osmium.geom.WKBFactory()
        self.water = []
        self.coast = []
        self.lanes = []

    def way(self, way):
        coastline = way.tags.get("natural") == "coastline"
        name = way.tags.get("name:en") or way.tags.get("name") or ""
        canal = way.tags.get("waterway") == "canal" and name in {
            "Suez Canal", "New Suez Canal", "Panama Canal"
        }
        if not (coastline or canal):
            return
        try:
            line = shapely.from_wkb(bytes.fromhex(self.factory.create_linestring(way)))
        except (RuntimeError, ValueError):
            return
        for part in shapely.get_parts(line.intersection(self.bounds)):
            if part.geom_type == "LineString" and not part.is_empty:
                if coastline:
                    self.coast.append(part)
                if canal:
                    self.lanes.append(list(part.coords))

    def area(self, area):
        if area.tags.get("natural") != "water" and area.tags.get("waterway") not in {
            "riverbank", "canal", "dock", "lock"
        } and area.tags.get("landuse") not in {"reservoir", "basin"}:
            return
        try:
            geometry = shapely.from_wkb(bytes.fromhex(self.factory.create_multipolygon(area)))
        except (RuntimeError, ValueError):
            return
        if not self.bounds.intersects(shapely.envelope(geometry)):
            return
        geometry = shapely.make_valid(geometry).intersection(self.bounds)
        if not geometry.is_empty:
            self.water.append(geometry)

    def coastal_water(self):
        network = shapely.union_all([self.bounds.boundary, *self.coast])
        areas, cuts, dangling, invalid = shapely.polygonize_full(shapely.get_parts(network))
        if not self.coast or not all(item.is_empty for item in (cuts, dangling, invalid)):
            raise ValueError("OSM shoreline does not partition the region completely.")
        faces = tuple(areas.geoms)
        tree = STRtree(faces)
        sides = defaultdict(lambda: [0, 0])
        # OSM directs coastlines with water on the right. Checking just beside
        # the boundary identifies each water face without enlarging the water.
        for line in self.coast:
            points = list(line.coords)
            for a, b in zip(points, points[1:]):
                dx, dy = b[0] - a[0], b[1] - a[1]
                run = math.hypot(dx, dy)
                if run == 0:
                    continue
                x, y = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
                for side, sign in enumerate((-1, 1)):
                    sample = Point(x + sign * dy / run * 0.000001,
                                   y - sign * dx / run * 0.000001)
                    for face in tree.query(sample, predicate="within"):
                        sides[face][side] += 1
        return [face for i, face in enumerate(faces) if sides[i][1] > 0 and sides[i][0] == 0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suez", required=True, type=Path)
    parser.add_argument("--panama", required=True, type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--lanes", required=True, type=Path)
    args = parser.parse_args()
    areas = []
    lanes = {}
    for region, bounds in REGIONS.items():
        handler = WaterAreas(bounds)
        handler.apply_file(str(getattr(args, region)), locations=True, idx="flex_mem")
        print(f"{region}: {len(handler.water)} source water areas")
        areas.append(shapely.union_all([*handler.water, *handler.coastal_water()]))
        lanes[region] = sorted(handler.lanes)
    args.output.write_text(shapely.to_geojson(GeometryCollection(areas)), encoding="utf-8")
    args.lanes.write_text(json.dumps(lanes, separators=(",", ":")) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
