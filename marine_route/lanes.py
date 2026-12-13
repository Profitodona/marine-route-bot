from dataclasses import replace
from itertools import combinations

import numpy as np
from shapely import get_parts
from shapely.geometry import LineString, Point
from shapely.ops import substring
from shapely.strtree import STRtree

from .arrows import Track, neighbors, pose_at
from .geography import LandMask
from .model import RouteError


def _lane_offset(tree, tracks, index, along):
    pose = pose_at(tracks[index].line, along)
    if pose is None:
        return 0.0
    close = list(neighbors(tree, tracks, index, pose, radius=22))
    if not close:
        return 0.0
    group = [(index, pose), *((other_index, other) for other_index, other, _ in close)]
    # All tracks measure lateral positions in the same orientation even when
    # their travel directions are opposite.
    reference = min(group, key=lambda member: member[0])[1].normal
    positions = [(member, (member_pose.point - pose.point) @ reference)
                 for member, member_pose in group]
    middle = np.mean([position for _, position in positions])
    # Keep the same side throughout a shared corridor. Sorting by the original
    # lateral coordinates would make the display lanes weave at small crossings.
    ordered = sorted(positions, key=lambda entry: entry[0])
    rank = next(i for i, (member, _) in enumerate(ordered) if member == index)
    line_width = max(tracks[member].width for member, _ in positions)
    spacing = 18 + 1.7 * line_width
    desired = middle + (rank - (len(group) - 1) / 2) * spacing
    return float(np.clip(desired, -25, 25) * (reference @ pose.normal))


def _ramp(distance, length):
    t = np.clip(distance / length, 0, 1)
    return t * t * (3 - 2 * t)


def _interpolate(distances, vertices, requested):
    return np.column_stack([np.interp(requested, distances, component) for component in vertices.T])


def bend_points(line):
    """Keep distinct visible turns as controls, excluding the fixed endpoints."""
    vertices = np.asarray(line.simplify(4).coords)
    candidates = []
    for a, b, c in zip(vertices, vertices[1:], vertices[2:]):
        incoming, outgoing = b - a, c - b
        scale = np.linalg.norm(incoming) * np.linalg.norm(outgoing)
        if scale > 0 and incoming @ outgoing / scale < 0.966:
            along = line.project(Point(b))
            if 10 < along < line.length - 10:
                candidates.append((incoming @ outgoing / scale, along, b))
    controls = []
    for _, along, b in sorted(candidates, key=lambda item: (item[0], item[1])):
        if all(abs(along - drawn) >= 34 for drawn, _ in controls):
            controls.append((along, b))
    return sorted(controls, key=lambda item: item[0])


def _bumped_line(line, at, displacement):
    length = line.length
    vertices = np.asarray(line.coords)
    distances = np.r_[0, np.cumsum(np.linalg.norm(np.diff(vertices, axis=0), axis=1))]
    requested = np.unique(np.r_[distances, np.arange(0, length, 7), at])
    points = _interpolate(distances, vertices, requested)
    radius = min(210, max(45, length * 0.24, np.linalg.norm(displacement) * 1.3))
    proximity = np.clip(np.abs(requested - at) / radius, 0, 1)
    ease = (1 - proximity ** 2) ** 2
    taper = _ramp(np.minimum(requested, length - requested), min(36, length / 3))
    trial = points + (ease * taper)[:, None] * displacement
    trial[0], trial[-1] = vertices[0], vertices[-1]
    return LineString(trial)


def _unit(vector):
    return vector / max(1e-8, np.linalg.norm(vector))


def _tangent(line, at):
    before = np.asarray(line.interpolate(max(0, at - 9)).coords[0])
    after = np.asarray(line.interpolate(min(line.length, at + 9)).coords[0])
    return _unit(after - before)


def _bezier(a, b, incoming, outgoing):
    reach = np.linalg.norm(b - a) * 0.30
    p, q = a + reach * incoming, b - reach * outgoing
    t = np.linspace(0, 1, 25)[:, None]
    s = 1 - t
    return s ** 3 * a + 3 * s ** 2 * t * p + 3 * s * t ** 2 * q + t ** 3 * b


def _curve_candidates(line, at, displacement, straighten):
    radius = min(245, max(58, line.length * 0.23, np.linalg.norm(displacement) * 1.45))
    middle = np.asarray(line.interpolate(at).coords[0]) + displacement
    for scale in (1, 0.75, 0.5, 0.32):
        begin, end = max(0, at - radius * scale), min(line.length, at + radius * scale)
        if min(at - begin, end - at) < 8:
            continue
        a = np.asarray(line.interpolate(begin).coords[0])
        b = np.asarray(line.interpolate(end).coords[0])
        incoming, outgoing = _tangent(line, begin), _tangent(line, end)
        if straighten:
            curves = (_bezier(a, b, incoming, outgoing), (a, b))
        else:
            tangent = _unit(b - a)
            curves = (np.vstack((_bezier(a, middle, incoming, tangent)[:-1],
                                 _bezier(middle, b, tangent, outgoing))),)
        for curve in curves:
            if straighten and LineString(curve).length >= end - begin - 1.5:
                continue
            yield LineString([*substring(line, 0, begin).coords[:-1], *curve,
                              *substring(line, end, line.length).coords[1:]])


def adjust_tracks(tracks, edits, transform, mask, center, width, height):
    """Apply local course edits while keeping both port approaches in place."""
    def clear(line):
        geographic = transform.transform(np.asarray(line.coords))
        return (line.is_simple and np.all(np.abs(geographic[:, 0]) <= 180.00000001)
                and mask.clear(tuple((x + center, y) for x, y in geographic)))

    for index, fraction, dx, dy, *modes in edits:
        if index >= len(tracks):
            raise RouteError("Участок изменился. Обновите предпросмотр маршрута.")
        track = tracks[index]
        displacement = np.array([dx * width, -dy * height])
        length = track.line.length
        if length < 16:
            raise RouteError("Этот участок слишком короткий для правки.")
        at = length * fraction
        mode = modes[0] if modes else ""
        trials = (_curve_candidates(track.line, at, displacement, mode == "straighten")
                  if mode else (_bumped_line(track.line, at, displacement),))
        line = next((trial for trial in trials if clear(trial)), None)
        if line is None and mode == "straighten":
            raise RouteError("Здесь спрямить линию по воде не удалось. Выберите другой сгиб.")
        if line is None:
            raise RouteError("Этот изгиб пересекает сушу или создаёт петлю. Попробуйте сдвинуть линию в сторону воды.")
        tracks[index] = replace(track, line=line)
    return tracks


def _fit_to_water(original, samples, shift, distance, transform, mask, center):
    blocked = np.zeros(len(samples), dtype=bool)
    for _ in range(5):
        trial = samples + shift
        geographic = transform.transform(trial)
        coordinates = tuple((x + center, y) for x, y in geographic)
        on_map = np.abs(geographic[:, 0]) <= 180.00000001
        if on_map.all() and mask.clear(coordinates):
            return LineString(trial)
        moving = np.linalg.norm(shift, axis=1) > 1e-8
        failed = [i for i in np.flatnonzero(moving[:-1] | moving[1:])
                  if not (on_map[i] and on_map[i + 1] and mask.clear(coordinates[i:i + 2]))]
        if not failed:
            break
        blocked[failed] = True
        blocked[np.asarray(failed) + 1] = True
        anchors = np.flatnonzero(blocked)
        right_index = np.clip(np.searchsorted(anchors, np.arange(len(samples))), 0, len(anchors) - 1)
        left_index = np.maximum(0, right_index - 1)
        nearest = np.minimum(np.abs(distance - distance[anchors[left_index]]),
                             np.abs(distance - distance[anchors[right_index]]))
        shift = shift * _ramp(nearest, 32)[:, None]
    return original


def _from_port(line: LineString, reverse: bool) -> LineString:
    return LineString(line.coords[::-1]) if reverse else line


def _port_rejoin(a: LineString, b: LineString):
    # A crossing far from their common port may be a genuine junction of
    # independent courses. Only a small approach on the map is considered.
    nearby_a = substring(a, 0, min(105, 0.65 * a.length))
    nearby_b = substring(b, 0, min(105, 0.65 * b.length))
    nearby = nearby_a.intersection(nearby_b)
    positions = []
    for part in get_parts(nearby):
        if part.is_empty:
            continue
        if isinstance(part, Point):
            junctions = (part,)
        elif isinstance(part, LineString):
            junctions = (Point(part.coords[0]), Point(part.coords[-1]))
        else:
            continue
        for junction in junctions:
            at_a, at_b = a.project(junction), b.project(junction)
            if min(at_a, at_b) > 3:
                positions.append((at_a, at_b, junction))
    return max(positions, key=lambda match: min(match[:2]), default=None)


def _join_port_approaches(tracks: list[Track], transform, mask: LandMask, center: float) -> list[Track]:
    ports = {}
    for index, track in enumerate(tracks):
        for reverse, point in ((False, track.line.coords[0]), (True, track.line.coords[-1])):
            ports.setdefault(tuple(round(x, 7) for x in point), []).append((index, reverse))
    for approaches in ports.values():
        for (i, reverse_i), (j, reverse_j) in combinations(approaches, 2):
            if i == j:
                continue
            a = _from_port(tracks[i].line, reverse_i)
            b = _from_port(tracks[j].line, reverse_j)
            rejoin = _port_rejoin(a, b)
            if rejoin is None:
                continue
            at_a, at_b, junction = rejoin
            if at_a <= at_b:
                stem, cut, branch, resume, index, reverse = a, at_a, b, at_b, j, reverse_j
            else:
                stem, cut, branch, resume, index, reverse = b, at_b, a, at_a, i, reverse_i
            prefix = list(substring(stem, 0, cut).coords)
            prefix[0], prefix[-1] = branch.coords[0], junction.coords[0]
            if LineString(prefix).equals(substring(branch, 0, resume)):
                continue
            joined = LineString([*prefix, *substring(branch, resume, branch.length).coords[1:]])
            geographic = transform.transform(np.asarray(joined.coords))
            if joined.is_simple and mask.clear(tuple((x + center, y) for x, y in geographic)):
                tracks[index] = replace(tracks[index], line=_from_port(joined, reverse))
    return tracks


def separate_tracks(tracks: list[Track], transform, mask: LandMask, center: float) -> list[Track]:
    """Spread coincident courses for display, keeping approaches and shoreline checks."""
    if len(tracks) < 2:
        return tracks
    tree = STRtree([track.line for track in tracks])
    result = []
    for index, track in enumerate(tracks):
        length = track.line.length
        if length < 45:
            result.append(track)
            continue
        uniform = np.linspace(0, length, int(np.ceil(length / 8)) + 1)
        offsets = np.array([_lane_offset(tree, tracks, index, along) for along in uniform])
        if not np.any(np.abs(offsets) >= 1):
            result.append(track)
            continue
        offsets = np.convolve(np.pad(offsets, (2, 2), mode="edge"), [1, 2, 3, 2, 1], mode="valid") / 9

        original_vertices = np.asarray(track.line.coords)
        lengths = np.linalg.norm(np.diff(original_vertices, axis=0), axis=1)
        original_distances = np.r_[0, np.cumsum(lengths)]
        distance = np.unique(np.r_[uniform, original_distances])
        samples = _interpolate(original_distances, original_vertices, distance)
        before = _interpolate(original_distances, original_vertices, distance - 5)
        after = _interpolate(original_distances, original_vertices, distance + 5)
        tangent = after - before
        normal = np.column_stack((-tangent[:, 1], tangent[:, 0]))
        normal /= np.maximum(1e-8, np.linalg.norm(normal, axis=1))[:, None]
        taper = _ramp(np.minimum(distance, original_distances[-1] - distance), 36)
        shift = normal * (np.interp(distance, uniform, offsets) * taper)[:, None]
        line = _fit_to_water(track.line, samples, shift, distance, transform, mask, center)
        result.append(replace(track, line=line))
    return _join_port_approaches(result, transform, mask, center)
