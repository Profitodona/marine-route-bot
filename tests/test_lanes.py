import pytest
from matplotlib.transforms import Affine2D
from shapely.geometry import LineString, Point, box

from marine_route.arrows import Track
from marine_route.geography import LandMask
from marine_route.lanes import _join_port_approaches, adjust_tracks, bend_points, separate_tracks
from marine_route.model import RouteError


TRACK = LineString([(30, 150), (370, 150)])
OPPOSITE = LineString(list(TRACK.coords)[::-1])
TO_GEOGRAPHY = Affine2D().scale(0.01)


def tracks_for(mask, *lines):
    styles = [Track(line, "#142e57", 2.2) for line in lines]
    separated = separate_tracks(styles, TO_GEOGRAPHY, mask, 0)
    for original, display in zip(lines, separated):
        assert display.line.coords[0] == original.coords[0]
        assert display.line.coords[-1] == original.coords[-1]
        geographic = tuple(map(tuple, TO_GEOGRAPHY.transform(display.line.coords)))
        assert mask.clear(geographic)
    return [track.line for track in separated]


def test_shared_tracks_separate_while_still_joining_the_same_ports():
    first, second = tracks_for(LandMask([]), TRACK, OPPOSITE)
    assert first.interpolate(0.5, normalized=True).y < 141
    assert second.interpolate(0.5, normalized=True).y > 159


def test_local_shoreline_conflict_does_not_cancel_separation_elsewhere():
    mask = LandMask([box(1.4, 1.53, 2.6, 1.70)])
    _, north = tracks_for(mask, TRACK, OPPOSITE)
    assert north.distance(Point(200, 150)) < 3
    assert north.distance(Point(95, 150)) > 8
    assert north.distance(Point(310, 150)) > 8


def test_three_coincident_tracks_get_distinct_lanes():
    lines = tracks_for(LandMask([]), TRACK, OPPOSITE, TRACK)
    middles = sorted(line.interpolate(0.5, normalized=True).y for line in lines)
    assert middles[1] - middles[0] > 15
    assert middles[2] - middles[1] > 15


def test_small_original_crossings_do_not_make_shared_lanes_weave():
    wavy = LineString([(370, 150), (300, 146), (240, 154), (160, 146),
                       (90, 154), (30, 150)])
    east, west = tracks_for(LandMask([]), TRACK, wavy)
    assert east.intersection(west).intersection(box(65, 0, 335, 300)).is_empty


def test_crossing_at_a_large_angle_does_not_create_parallel_lanes():
    across = LineString([(210, 80), (210, 220)])
    tracks = tracks_for(LandMask([]), TRACK, across)
    assert tracks[0].equals_exact(TRACK, 1e-8)
    assert tracks[1].equals_exact(across, 1e-8)


def test_rejoining_port_tracks_share_the_approach_and_keep_their_direction():
    first = LineString([(30, 150), (58, 150), (95, 166), (135, 142), (280, 135)])
    second = LineString([(280, 230), (135, 193), (95, 166), (55, 132), (30, 150)])
    tracks = [Track(first, "#142e57", 2.2), Track(second, "#607d88", 2.2)]
    for_polyline = _join_port_approaches(tracks, TO_GEOGRAPHY, LandMask([]), 0)
    outgoing, incoming = (track.line for track in for_polyline)
    assert outgoing.coords[0] == incoming.coords[-1] == (30, 150)
    assert outgoing.coords[-1] == first.coords[-1]
    assert incoming.coords[0] == second.coords[0]
    assert outgoing.intersection(incoming).length > 65
    assert (55, 132) not in incoming.coords


def test_port_tracks_keep_an_independent_crossing_farther_offshore():
    first = LineString([(30, 150), (160, 170), (280, 150)])
    second = LineString([(30, 150), (120, 115), (160, 170), (280, 235)])
    tracks = [Track(first, "#142e57", 2.2), Track(second, "#607d88", 2.2)]
    updated = _join_port_approaches(tracks, TO_GEOGRAPHY, LandMask([]), 0)
    assert updated[0].line.equals_exact(first, 1e-8)
    assert updated[1].line.equals_exact(second, 1e-8)


def test_drag_bends_a_water_segment_but_keeps_both_ports_fixed():
    tracks = [Track(TRACK, "#142e57", 2.2)]
    edited, = adjust_tracks(tracks, [(0, 0.5, 0, -0.15)], TO_GEOGRAPHY, LandMask([]), 0, 400, 300)
    assert edited.line.coords[0] == TRACK.coords[0]
    assert edited.line.coords[-1] == TRACK.coords[-1]
    assert edited.line.interpolate(0.5, normalized=True).y == pytest.approx(195)
    assert edited.line.is_simple


def test_drag_rejects_a_bend_across_land():
    tracks = [Track(TRACK, "#142e57", 2.2)]
    island = LandMask([box(1.9, 1.8, 2.1, 2.1)])
    with pytest.raises(RouteError, match="пересекает сушу"):
        adjust_tracks(tracks, [(0, 0.5, 0, -0.15)], TO_GEOGRAPHY, island, 0, 400, 300)
    assert tracks[0].line.equals_exact(TRACK, 1e-8)


def test_straightening_replaces_local_zigzags_and_keeps_the_ports():
    line = LineString([(30, 150), (142, 150), (170, 170), (195, 141),
                       (222, 169), (254, 150), (370, 150)])
    bends = bend_points(line)
    assert len(bends) >= 2
    along, _ = min(bends, key=lambda bend: abs(bend[0] - line.length / 2))
    for mode, shift in [("straighten", 0), ("smooth", -0.035)]:
        edited, = adjust_tracks([Track(line, "#142e57", 2.2)], [(0, along / line.length, 0, shift, mode)],
                                 TO_GEOGRAPHY, LandMask([]), 0, 400, 300)
        assert edited.line.coords[0] == line.coords[0] and edited.line.coords[-1] == line.coords[-1]
        assert len(bend_points(edited.line)) < len(bends)
        assert edited.line.length < line.length


def test_straighten_never_cuts_through_an_island():
    route = LineString([(20, 100), (160, 100), (160, 170), (245, 170), (245, 100), (380, 100)])
    island = LandMask([box(1.63, 0.85, 2.42, 1.67)])
    tracks = [Track(route, "#142e57", 2.2)]
    assert island.clear(tuple(map(tuple, TO_GEOGRAPHY.transform(route.coords))))
    with pytest.raises(RouteError, match="по воде не удалось"):
        adjust_tracks(tracks, [(0, 0.5, 0, 0, "straighten")], TO_GEOGRAPHY, island, 0, 400, 300)
    assert tracks[0].line.equals_exact(route, 1e-8)
