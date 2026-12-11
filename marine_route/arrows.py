from dataclasses import dataclass
import math

from matplotlib.patches import Polygon as ArrowPatch
from matplotlib.transforms import Bbox
import numpy as np
from shapely.geometry import LineString, Point, Polygon, box
from shapely.strtree import STRtree

from .geography import LandMask


@dataclass(frozen=True)
class Track:
    line: LineString
    color: str
    width: float


@dataclass(frozen=True)
class Pose:
    point: np.ndarray
    tangent: np.ndarray

    @property
    def normal(self):
        return np.array([-self.tangent[1], self.tangent[0]])


def pose_at(line, along):
    point = line.interpolate(along)
    before = line.interpolate(max(0, along - 6))
    after = line.interpolate(min(line.length, along + 6))
    direction = np.array([after.x - before.x, after.y - before.y])
    length = np.linalg.norm(direction)
    if length:
        return Pose(np.array([point.x, point.y]), direction / length)
    return None


def neighbors(tree, tracks, i, pose, radius=11):
    point = Point(pose.point)
    near = sorted(tree.query(point, predicate="dwithin", distance=radius),
                  key=lambda j: (point.distance(tracks[j].line), j))
    for j in near:
        if j == i:
            continue
        line = tracks[j].line
        along = line.project(point)
        if not 13 <= along <= line.length - 13:
            continue
        other = pose_at(line, along)
        if other is not None and abs(pose.tangent @ other.tangent) >= 0.86:
            yield j, other, along


def arrow_windows(length: float):
    if length < 27:
        return
    count = math.ceil(length / 215)
    step = length / count
    for window in range(count):
        yield tuple((window + fraction) * step for fraction in
                    (0.50, 0.38, 0.62, 0.25, 0.75, 0.14, 0.86))


def _arrowhead(track: Track, along: float):
    reach = 7 + 0.7 * track.width
    if not reach + 3 <= along <= track.line.length - reach - 3:
        return None
    base = track.line.interpolate(along - reach)
    tip = track.line.interpolate(along + reach)
    chord = LineString((base, tip))
    if chord.length < 1.9 * reach or any(
            track.line.interpolate(along + fraction * reach).distance(chord) > 1.5
            for fraction in (-0.5, 0, 0.5)):
        return None
    # Both the tip and the midpoint of the base sit on the rendered stroke.
    direction = np.array([tip.x - base.x, tip.y - base.y]) / chord.length
    normal = np.array([-direction[1], direction[0]])
    wings = normal * (3.2 + 1.15 * track.width)
    center = np.array([base.x, base.y])
    return np.array([[tip.x, tip.y], center + wings, center - wings]), direction


def _near_crossing(index, tracks, tree, footprint, point, direction):
    for other in tree.query(footprint, predicate="intersects"):
        if other == index:
            continue
        path = tracks[other].line
        pose = pose_at(path, path.project(point))
        if pose is not None and abs(direction @ pose.tangent) < 0.79:
            return True
    return False


def place_arrows(ax, tracks: list[Track], mask: LandMask, center: float, occupied: list[Bbox]):
    tree = STRtree([track.line for track in tracks])
    transform = ax.transData.inverted()
    reserved = [box(*bounds.extents) for bounds in occupied]
    for index, track in enumerate(tracks):
        for choices in arrow_windows(track.line.length):
            for along in choices:
                arrow = _arrowhead(track, along)
                if arrow is None:
                    continue
                vertices, direction = arrow
                footprint = Polygon(vertices).buffer(2.5)
                left, bottom, right, top = footprint.bounds
                if (not ax.bbox.contains(left, bottom) or not ax.bbox.contains(right, top)
                        or any(footprint.intersects(area) for area in reserved)
                        or _near_crossing(index, tracks, tree, footprint,
                                          track.line.interpolate(along), direction)):
                    continue
                geo = transform.transform(vertices)
                coordinates = tuple((x + center, y) for x, y in geo)
                if np.max(np.abs(geo[:, 0])) >= 180 or not mask.clear_area(coordinates):
                    continue
                ax.add_patch(ArrowPatch(geo, closed=True, facecolor=track.color,
                                        edgecolor="none", zorder=5))
                reserved.append(footprint)
                occupied.append(Bbox.from_extents(*footprint.bounds))
                break
