from dataclasses import replace

import numpy as np
from shapely.geometry import LineString
from shapely.strtree import STRtree

from .arrows import Track, neighbors, pose_at
from .geography import LandMask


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
    return result
