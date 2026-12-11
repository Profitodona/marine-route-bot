from itertools import combinations

from matplotlib.figure import Figure
from matplotlib.colors import to_rgba
import pytest
from shapely.geometry import LineString, Point, Polygon, box

from marine_route.arrows import Track, place_arrows
from marine_route.geography import LandMask


def chart(mask, routes, map_width=4):
    figure = Figure(figsize=(map_width, 3), dpi=100)
    ax = figure.add_axes((0, 0, 1, 1), xlim=(0, map_width), ylim=(0, 3))
    tracks = [Track(LineString(ax.transData.transform(points)), color, 2.2)
              for color, points in routes.items()]
    place_arrows(ax, tracks, mask, 0, [])
    paths = {to_rgba(color): LineString(points) for color, points in routes.items()}
    glyphs = {color: [] for color in paths}
    for patch in ax.patches:
        color = patch.get_facecolor()
        vertices = patch.get_xy()
        tip = Point(vertices[0])
        base = Point((vertices[1] + vertices[2]) / 2)
        path = paths[color]
        assert path.distance(tip) < 1e-8
        assert path.distance(base) < 1e-8
        assert path.project(tip) > path.project(base)
        assert mask.clear_area(tuple(map(tuple, vertices[:-1])))
        glyphs[color].append(Polygon(vertices))
    shapes = [shape for group in glyphs.values() for shape in group]
    assert all(not a.intersects(b) for a, b in combinations(shapes, 2))
    return glyphs


def test_narrow_waterway_staggers_arrows_along_the_shared_track():
    banks = [box(-1, -1, 5, 1.405), box(-1, 1.595, 5, 4)]
    glyphs = chart(LandMask(banks), {"#142e57": [(0.3, 1.5), (3.7, 1.5)],
                                   "#607d88": [(3.7, 1.5), (0.3, 1.5)]})
    for color in ("#142e57", "#607d88"):
        assert len(glyphs[to_rgba(color)]) == 2
        assert all(glyph.centroid.y == pytest.approx(1.5) for glyph in glyphs[to_rgba(color)])


def test_long_outbound_and_return_lines_have_regular_arrows():
    glyphs = chart(LandMask([]), {"#142e57": [(0.3, 1.3), (9.7, 1.3)],
                                 "#607d88": [(9.7, 1.7), (0.3, 1.7)]}, map_width=10)
    for color in ("#142e57", "#607d88"):
        centers = sorted(glyph.centroid.x for glyph in glyphs[to_rgba(color)])
        assert len(centers) == 5
        assert all(b - a == pytest.approx(1.88) for a, b in zip(centers, centers[1:]))


def test_arrow_moves_off_a_sharp_bend_and_stays_on_the_line():
    glyphs = chart(LandMask([]), {"#142e57": [(0.5, 0.5), (1.4, 0.5), (1.4, 1.4)]})
    arrow, = glyphs[to_rgba("#142e57")]
    assert arrow.distance(Point(1.4, 0.5)) > 0.05


def test_arrows_leave_a_crossing_clear():
    glyphs = chart(LandMask([]), {"#142e57": [(0.5, 1.5), (2.3, 1.5)],
                                 "#607d88": [(1.4, 0.6), (1.4, 2.4)]})
    point = Point(1.4, 1.5)
    assert all(len(group) == 1 for group in glyphs.values())
    assert all(glyph.distance(point) > 0.05 for color in ("#142e57", "#607d88")
               for glyph in glyphs[to_rgba(color)])


def test_arrow_checks_the_interior_and_crosses_the_antimeridian_safely():
    arrow = ((179.8, 0), (-179.8, 0), (-179.8, 0.2), (179.8, 0.2))
    island = box(-179.95, 0.05, -179.9, 0.15)
    mask = LandMask([island])
    assert mask.clear((*arrow, arrow[0]))
    assert not mask.clear_area(arrow)
    assert LandMask([]).clear_area(arrow)
