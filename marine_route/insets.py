from itertools import combinations
from math import hypot

from matplotlib.transforms import Bbox
from shapely.geometry import box


def centered_frame(view, width, height, center, margin=6):
    left = min(max(center[0] - width / 2, view.x0 + margin), view.x1 - width - margin)
    bottom = min(max(center[1] - height / 2, view.y0 + margin), view.y1 - height - margin)
    return Bbox.from_bounds(left, bottom, width, height)


def inset_guides(source, frame):
    if source.overlaps(frame):
        return ()
    sx, sy = source.x0 + source.width / 2, source.y0 + source.height / 2
    fx, fy = frame.x0 + frame.width / 2, frame.y0 + frame.height / 2
    horizontal_gap = max(frame.x0 - source.x1, source.x0 - frame.x1)
    vertical_gap = max(frame.y0 - source.y1, source.y0 - frame.y1)
    if horizontal_gap > 0 and (vertical_gap <= 0 or abs(fx - sx) >= abs(fy - sy)):
        a, b = (source.x1, frame.x0) if fx >= sx else (source.x0, frame.x1)
        return (((a, source.y0), (b, frame.y0)), ((a, source.y1), (b, frame.y1)))
    if vertical_gap > 0:
        a, b = (source.y1, frame.y0) if fy >= sy else (source.y0, frame.y1)
        return (((source.x0, a), (frame.x0, b)), ((source.x1, a), (frame.x1, b)))
    return ()


def inset_layout(view, markers, occupied, tracks, position=None):
    """Choose one close group of ports and an empty display area for its detail."""
    points = tuple(dict.fromkeys(markers))
    pairs = [(hypot(a[0] - b[0], a[1] - b[1]), a, b) for a, b in combinations(points, 2)]
    if not pairs:
        return None
    gap, a, b = min(pairs)
    if gap > min(view.width, view.height) * 0.085:
        return None
    u, v = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    for scale in (position[2],) if position else (1, 0.85):
        width, height = view.width * 0.235 * scale, view.height * 0.25 * scale
        # Keep the original display aspect and add space around the markers.
        height_on_map = max(80, abs(a[1] - b[1]) + 46, (abs(a[0] - b[0]) + 60) * height / width)
        width_on_map = height_on_map * width / height
        left = max(view.x0, min(u - width_on_map / 2, view.x1 - width_on_map))
        bottom = max(view.y0, min(v - height_on_map / 2, view.y1 - height_on_map))
        source = Bbox.from_bounds(left, bottom, width_on_map, height_on_map)
        if position:
            return source, centered_frame(view, width, height, position[:2])
        frames = [Bbox.from_bounds(x, y, width, height)
                  for x in (view.x0 + 26, view.x1 - width - 26,
                            (view.x0 + view.x1 - width) / 2)
                  for y in (view.y0 + 32, view.y1 - height - 26,
                            (view.y0 + view.y1 - height) / 2)]
        for frame in sorted(frames, key=lambda item: hypot(item.x0 + width / 2 - u,
                                                           item.y0 + height / 2 - v)):
            padded = frame.padded(12)
            footprint = box(*padded.extents)
            if (not padded.overlaps(source)
                    and not any(padded.overlaps(item) for item in occupied)
                    and not any(track.intersects(footprint) for track in tracks)):
                return source, frame
    return None
