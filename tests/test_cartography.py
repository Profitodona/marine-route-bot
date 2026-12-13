from dataclasses import replace
from io import BytesIO

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.transforms import Bbox
from PIL import Image
import pytest
from shapely.geometry import LineString, Point, box

from marine_route.geography import LandMask, land_mask, wrapped_lines
from marine_route.insets import inset_layout
from marine_route.model import ComputedRoute, Leg, Port, RouteError, RouteSpec
from marine_route.ports import Catalog, DATA
from marine_route.render import annotate_ports, extent, legend_rows, port_call_labels, render, sanitize_logo
from marine_route.routing import RoutingEngine, WGS84, _shorten_port_approach, distance, local_detour, soften


@pytest.fixture(scope="module")
def engine():
    return RoutingEngine()


@pytest.fixture(scope="module")
def control(engine):
    codes = engine.catalog.sequence("Shanghai-Pusan-Vladivostok-Shanghai")
    return engine.calculate(RouteSpec("Control", codes, split=3))


def test_aliases():
    catalog = Catalog()
    assert catalog.sequence("Шанхай → Busan → RU VVO") == ("CNSGH", "KRPUS", "RUVVO")
    assert catalog.resolve("Busan").name == "Pusan"
    with pytest.raises(RouteError, match="не найден"):
        catalog.resolve("Missing fictional port")


@pytest.mark.parametrize("name", ("Tianjin", "Xingang", "Xingang/Tianjin", "Tianjin / Xingang",
                                  "Тяньцзинь", "Синьган / Тяньцзинь", "CN TXG"))
def test_tianjin_names_resolve_to_the_same_maritime_port(name):
    port = Catalog(path=DATA / "demo_ports.csv").resolve(name)
    assert port.code == "CNTXG"
    assert port.name == "Tianjin (Xingang)"


def test_alternate_names_with_slash_are_one_stop():
    catalog = Catalog(path=DATA / "demo_ports.csv")
    assert catalog.sequence("Shanghai-Xingang/Tianjin-Pusan") == ("CNSGH", "CNTXG", "KRPUS")
    with pytest.raises(RouteError, match="названия одного порта"):
        catalog.resolve("Shanghai/Pusan")


@pytest.mark.parametrize("reverse", [False, True])
def test_south_brazil_ports_connect_through_their_estuaries(engine, reverse):
    codes = engine.catalog.sequence("Itajai -  Paranagua  - Santos")
    assert codes == ("BRITJ", "BRPNG", "BRSSZ")
    incoming, outgoing = engine.calculate(RouteSpec("Brazil", codes[::-1] if reverse else codes)).legs
    galheta = box(-48.37, -25.62, -48.28, -25.54)
    assert incoming.points[-1] == outgoing.points[0] == incoming.end.approach
    for leg in (incoming, outgoing):
        assert engine.mask.clear(leg.points)
        assert LineString(leg.points).intersects(galheta)


@pytest.mark.parametrize("japanese_port", ("Nagoya, Aichi", "Osaka"))
def test_vladivostok_connects_to_japan_through_the_kanmon_strait(engine, japanese_port):
    japan = engine.catalog.resolve(japanese_port).code
    route = engine.calculate(RouteSpec("Japan service", (japan, "RUVVO", japan), split=2))
    for leg in route.legs:
        assert engine.mask.clear(leg.points)
        assert LineString(leg.points).intersects(box(130.84, 33.88, 131.04, 34.05))


@pytest.mark.parametrize(("asian_port", "max_km"), (
    ("Shanghai", 11000), ("Vladivostok", 10000), ("Nagoya, Aichi", 9500), ("Osaka", 10000),
))
def test_seattle_uses_the_north_pacific_in_both_directions(engine, asian_port, max_km):
    origin = engine.catalog.resolve(asian_port).code
    seattle = engine.catalog.resolve("Seattle").code
    route = engine.calculate(RouteSpec("Pacific service", (origin, seattle, origin), split=2))
    for leg in route.legs:
        assert engine.mask.clear(leg.points)
        edges = tuple(zip(leg.points, leg.points[1:]))
        assert sum(distance(a, b) for a, b in edges) < max_km
        assert sum(abs(a[0] - b[0]) > 180 for a, b in edges) == 1
        assert min(lat for _, lat in leg.points) > 25
        ocean = tuple(point for point in leg.points if point[0] >= 158 or point[0] <= -135)
        assert len(ocean) > 100
        _, _, shortest = WGS84.inv(*ocean[0], *ocean[-1])
        assert WGS84.line_length(*zip(*ocean)) == pytest.approx(shortest, abs=1, rel=0)
    center, (west, east, _, _), _ = extent((route,))
    assert abs(center) > 160
    assert east - west < 140


@pytest.mark.skipif(not (DATA / "ports.csv").is_file(), reason="The full port catalog is optional.")
def test_turkish_schedule_port_names_have_a_continuous_water_route(engine):
    codes = engine.catalog.sequence("Istanbul (Mardas) → Safiport → Sanko")
    assert codes == ("TRMAD", "TRDRC", "TRADY")
    route = engine.calculate(RouteSpec("Turkey", codes))
    assert all(engine.mask.clear(leg.points) for leg in route.legs)
    assert LineString(route.legs[-1].points).intersects(box(26.36, 40.12, 26.48, 40.23))


@pytest.mark.skipif(not (DATA / "ports.csv").is_file(), reason="The full port catalog is optional.")
def test_full_directory_disambiguates_ports():
    catalog = Catalog()
    assert len(catalog.ports) > 10000
    with pytest.raises(RouteError, match="неоднозначно"):
        catalog.resolve("Rotterdam")
    assert catalog.resolve("Rotterdam/NLRTM").code == "NLRTM"
    assert catalog.resolve("Nagoya").code == "JPNGO"
    assert catalog.resolve("Jakarta").code == "IDJKT"
    assert catalog.resolve("Port of Jakarta").code == "IDJKT"
    assert catalog.resolve("CNTNJ").code == "CNTNJ"
    assert catalog.resolve("CNXGA").code == "CNXGA"


def test_tianjin_city_stop_has_a_water_approach(engine):
    codes = engine.catalog.sequence("Shanghai → Xingang/Tianjin → Pusan")
    route = engine.calculate(RouteSpec("Tianjin service", codes))
    incoming, outgoing = route.legs
    assert incoming.end.code == outgoing.start.code == "CNTXG"
    assert incoming.points[-1] == outgoing.points[0]
    assert all(engine.mask.clear(leg.points) for leg in route.legs)
    assert sum(distance(a, b) for a, b in zip(outgoing.points, outgoing.points[1:])) < 1600


def test_tianjin_links_to_vladivostok_around_korea(engine):
    codes = engine.catalog.sequence("Vladivostok → Tianjin")
    leg, = engine.calculate(RouteSpec("Bohai service", codes)).legs
    assert engine.mask.clear(leg.points)
    assert LineString(leg.points).intersects(box(128.7, 34.3, 129.6, 35.25))


def test_control_return_uses_three_seas(engine, control):
    assert [leg.end.name for leg in control.legs] == ["Pusan", "Vladivostok", "Shanghai"]
    for leg in control.legs:
        assert engine.mask.clear(leg.points)
        assert leg.points[0] == leg.start.approach
        assert leg.points[-1] == leg.end.approach
    line = LineString(control.legs[-1].points)
    zones = (box(130, 37, 135, 42), box(128.7, 34.3, 129.6, 35.25),
             box(122.25, 30, 127.0, 32.2))
    intersections = [line.intersection(zone) for zone in zones]
    assert all(not geometry.is_empty for geometry in intersections)
    positions = [line.project(geometry.representative_point()) for geometry in intersections]
    assert positions == sorted(positions)
    endpoints = (control.legs[-1].points[0], control.legs[-1].points[-1])
    assert not engine.mask.clear(endpoints)


def test_gibraltar_strait():
    mask = land_mask()
    assert mask.clear(((-5.95, 35.96), (-5.65, 35.96), (-5.32, 35.96), (-5.02, 36.0)))
    assert not mask.clear(((-5.6, 35.70), (-5.6, 36.12)))


@pytest.mark.parametrize(("sequence", "passage", "maximum"), [
    ("EGPSD;EGSUZ", box(32.29, 30.50, 32.39, 30.81), 200),
    ("PABLB;PAONX", box(-79.90, 9.10, -79.65, 9.22), 110),
])
@pytest.mark.skipif(not all((DATA / name).is_file()
                            for name in ("ports.csv", "canal_water.geojson", "canal_lanes.json")),
                    reason="The full port and canal data are optional.")
def test_real_canals(engine, sequence, passage, maximum):
    route = engine.calculate(RouteSpec("Canal", engine.catalog.sequence(sequence)))
    points = route.legs[0].points
    assert LineString(points).intersects(passage)
    assert engine.mask.clear(points)
    assert sum(distance(a, b) for a, b in zip(points, points[1:])) < maximum
    assert not engine.mask.clear((points[0], points[-1]))


@pytest.mark.skipif(not (DATA / "ports.csv").is_file(), reason="The full port catalog is optional.")
def test_generic_searoute(engine):
    route = engine.calculate(RouteSpec("Asia", engine.catalog.sequence("SGSIN;HKHKG")))
    points = route.legs[0].points
    assert len(points) > 4
    assert engine.mask.clear(points)


def test_land_repair_and_corner_checks():
    mask = LandMask([box(-0.15, -0.07, 0.15, 0.07)])
    a, b = (-0.29, 0), (0.29, 0)
    assert not mask.clear((a, b))
    detour = local_detour(a, b, mask)
    assert detour is not None
    assert detour[0] == a and detour[-1] == b
    assert mask.clear(soften(detour, mask))
    with pytest.raises(RouteError, match="сушу"):
        soften((a, b), mask)


def test_smoothing_removes_small_zigzags_and_keeps_both_ports():
    points = ((0.0, 0.0), *((i / 10, (-1) ** i * 0.014) for i in range(1, 15)), (1.5, 0.0))
    assert soften(points, LandMask([])) == (points[0], points[-1])


def test_smoothing_rounds_open_corners_even_when_a_coastal_turn_cannot_be_cut():
    points = ((-0.8, 0), (-0.2, 0), (-0.2, 0.65), (0.6, 0.65), (0.6, 0.08), (1.2, 0.08))
    mask = LandMask([box(-0.42, 0.00001, -0.20001, 0.32)])
    smoothed = soften(points, mask)
    assert (smoothed[0], smoothed[-1]) == (points[0], points[-1])
    assert points[1] in smoothed
    assert points[3] not in smoothed
    assert mask.clear(smoothed)


def test_smoothing_keeps_the_short_side_of_the_antimeridian():
    points = ((179.2, 25), (179.7, 25.008), (-179.7, 24.995), (-179.2, 25))
    mask = LandMask([box(-2, 20, 2, 30)])
    assert soften(points, mask) == (points[0], points[-1])


def test_harbor_shortcut_replaces_a_backtrack_when_the_chord_is_clear():
    points = ((0, 0), (0.30, 0), (0.30, 0.20), (0.05, 0.20), (0.05, .75), (1.60, .75))
    result = _shorten_port_approach(points, LandMask([]))
    assert result == (points[0], points[-2], points[-1])


def test_harbor_shortcut_does_not_cut_across_an_island():
    points = ((0, 0), (0.50, 0), (0.50, .65), (.08, .65), (.08, .9))
    mask = LandMask([box(.02, .12, .36, .57)])
    assert mask.clear(points)
    assert _shorten_port_approach(points, mask) == points


@pytest.mark.skipif(not (DATA / "ports.csv").is_file(), reason="The full port catalog is optional.")
def test_vostochny_leg_enters_port_without_passing_and_returning(engine):
    codes = engine.catalog.sequence("Pusan-Vladivostok-Vostochny-Shanghai")
    northbound, approach, return_leg = engine.calculate(RouteSpec("Port approach", codes, split=3)).legs
    assert all(engine.mask.clear(leg.points) for leg in (northbound, approach, return_leg))
    incoming, leaving = LineString(approach.points), LineString(return_leg.points)
    assert incoming.is_simple
    assert incoming.intersection(leaving).equals(Point(approach.points[-1]))
    assert not LineString(northbound.points).intersects(leaving)
    assert sum(distance(a, b) for a, b in zip(approach.points, approach.points[1:])) < 215


def test_narrow_canal_uses_water_polygon_and_rechecks_smoothing():
    barrier = box(-0.4, -0.3, 0.4, 0.3)
    vertices = ((-0.7, -0.15), (-0.2, -0.15), (-0.2, 0.11), (0.7, 0.11))
    channel = LineString(vertices).buffer(0.001)
    assert not LandMask([barrier]).clear(vertices)
    mask = LandMask([barrier], open_water=[channel])
    assert mask.clear(vertices)
    assert soften(vertices, mask) == vertices
    assert not mask.clear((vertices[0], vertices[-1]))


def test_antimeridian_checks_both_sides():
    route = ((179.3, 25), (-179.3, 25))
    pieces = list(wrapped_lines(route))
    assert len(pieces) == 2
    assert sum(line.length for line in pieces) == pytest.approx(1.4)
    assert LandMask([box(-2, 20, 2, 30)]).clear(route)
    assert not LandMask([box(-179.9, 24, -179.7, 26)]).clear(route)
    assert not LandMask([box(179.7, 24, 179.9, 26)]).clear(route)


@pytest.mark.parametrize(("fmt", "magic"), [("png", b"\x89PNG"), ("svg", b"<?xml"), ("pdf", b"%PDF-")])
def test_export_formats(engine, control, fmt, magic):
    data = render((control,), engine.mask, fmt)
    assert data.startswith(magic)
    assert len(data) > 20000
    if fmt == "png":
        image = Image.open(BytesIO(data))
        assert image.size == (2048, 1280)


def test_extent_multiple_routes(control):
    center, limits, ratio = extent((control, control))
    assert 121 < center < 132
    assert limits[0] < -7 and limits[1] > 7 and ratio >= 1


def test_closed_route_shows_its_start_port_once(control):
    labels = port_call_labels((control,))
    assert labels["CNSGH"] == "1 · Shanghai"
    assert labels["KRPUS"] == "2 · Pusan"
    assert labels["RUVVO"] == "3 · Vladivostok"
    assert port_call_labels((control, control))["CNSGH"] == "A1, B1 · Shanghai"


def test_legend_wraps_but_lists_every_stop_in_order():
    ports = tuple(Port(f"P{i}", f"Container Port {i}", (float(i), 0)) for i in range(1, 13))
    stops = (*ports, ports[0])
    legs = tuple(Leg(a, b, (a.location, b.location)) for a, b in zip(stops, stops[1:]))
    route = ComputedRoute(RouteSpec("Service", tuple(port.code for port in stops), split=12), legs)
    outbound, returning = [text for _, text in legend_rows(route, False)]
    assert "\n" in outbound
    assert " ".join(outbound.split()) == "Outbound | " + " – ".join(port.name for port in ports)
    assert " ".join(returning.split()) == "Return | Container Port 12 – Container Port 1"


def test_open_route_keeps_the_number_for_its_final_port(control):
    open_route = ComputedRoute(RouteSpec("Open service", control.spec.codes[:-1]), control.legs[:-1])
    assert port_call_labels((open_route,))["RUVVO"] == "3 · Vladivostok"


def test_port_label_tries_the_open_side_before_moving_farther():
    figure = Figure(figsize=(5, 3), dpi=72)
    canvas = FigureCanvasAgg(figure)
    ax = figure.add_subplot()
    u, v = ax.transData.transform((0.75, 0.5))
    occupied = [Bbox.from_extents(u - 16, v - 21, u + 4, v + 25)]
    annotate_ports(ax, canvas.get_renderer(), {"KRPUS": ("5 · Pusan", 0.75, 0.5)}, occupied, [])
    assert ax.texts[0].get_position() == (10, 9)


def test_vladivostok_terminal_qualifies_the_stop_and_keeps_the_water_approach(engine):
    codes = engine.catalog.sequence("Pusan → Владивосток (ВМТП) → Владивосток/Соллерс → Shanghai")
    assert codes == ("KRPUS", "RUVVO:VMTP", "RUVVO:SOLLERS", "CNSGH")
    assert engine.catalog.resolve("Рыбный порт").code == "RUVVO:FISH"
    assert engine.catalog.resolve("Владивосток").code == "RUVVO"
    inbound, same_harbor, outbound = engine.calculate(RouteSpec("Terminal calls", codes, split=3)).legs
    assert engine.mask.clear(inbound.points) and engine.mask.clear(outbound.points)
    assert same_harbor.points == (inbound.points[-1],) == (outbound.points[0],)
    assert list(wrapped_lines(same_harbor.points)) == []
    assert same_harbor.start.name == "Vladivostok (VMTP)"


@pytest.mark.skipif(not (DATA / "ports.csv").is_file(), reason="The full port catalog is optional.")
def test_first_container_terminal_qualifies_saint_petersburg_only(engine):
    assert engine.catalog.resolve("Санкт-Петербург (ПКТ)").parent_code == "RULED"
    assert engine.catalog.resolve("ПКТ").code == "RULED:FCT"
    with pytest.raises(RouteError):
        engine.catalog.resolve("Владивосток (ПКТ)")


def test_inset_uses_free_space_and_requires_nearby_markers():
    view = Bbox.from_bounds(0, 0, 2048, 1280)
    markers = [(1350, 1030), (1410, 1050), (250, 300)]
    legend = Bbox.from_extents(60, 950, 900, 1200)
    logo = Bbox.from_extents(1795, 1100, 1990, 1220)
    tracks = [LineString([(200, 400), markers[0], markers[1], (1000, 50)])]
    source, frame = inset_layout(view, markers, [legend, logo], tracks)
    assert all(source.contains(*marker) for marker in markers[:2])
    assert not frame.overlaps(legend) and not frame.overlaps(logo)
    assert all(not line.intersects(box(*frame.extents)) for line in tracks)
    assert inset_layout(view, [markers[0], markers[2]], [], tracks) is None
    assert inset_layout(view, markers, [view], tracks) is None


def test_inset_is_rendered_only_when_enabled():
    ports = (Port("A", "A", (1, 0)), Port("B", "B", (1.3, 0.1)), Port("C", "C", (10, 0)))
    legs = tuple(Leg(a, b, (a.location, b.location)) for a, b in zip(ports, ports[1:]))
    spec = RouteSpec("Close ports", ("A", "B", "C"), inset=True)
    with_detail = render((ComputedRoute(spec, legs),), LandMask([]), "svg")
    without_detail = render((ComputedRoute(replace(spec, inset=False), legs),), LandMask([]), "svg")
    assert b"Port detail" in with_detail
    assert b"Port detail" not in without_detail


def test_logo_validation():
    original = BytesIO()
    Image.new("RGB", (800, 100), "#183554").save(original, "JPEG")
    logo = Image.open(BytesIO(sanitize_logo(original.getvalue())))
    assert logo.format == "PNG" and logo.size == (600, 75)
    with pytest.raises(RouteError, match="PNG или JPEG"):
        sanitize_logo(b"not an image")
