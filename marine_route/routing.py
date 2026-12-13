from functools import lru_cache
from dataclasses import replace
import heapq
import json
import math

import networkx as nx
import numpy as np
from pyproj import Geod
import searoute
from searoute.searoute import setup_M, setup_P
from shapely.geometry import LineString

from .geography import LandMask, land_mask, longitude, unwrap
from .model import ComputedRoute, Leg, Port, RouteError, RouteSpec, XY
from .ports import Catalog, DATA

VLADIVOSTOK_EXIT: tuple[XY, ...] = ((131.80, 43.066), (131.75, 43.02), (131.685, 42.98),
                                    (131.683, 42.91), (131.73, 42.86), (132.07, 42.60))

# Commercial chart lanes with different centerlines for each direction.
# Every resulting segment, including the port approaches, is still validated.
CHART_LANES: dict[tuple[str, str], tuple[XY, ...]] = {
    ("CNSGH", "KRPUS"): ((122.35, 31.25), (123.55, 31.42), (125.65, 32.10),
                         (127.40, 33.25), (128.67, 34.24), (129.04, 34.73)),
    ("KRPUS", "RUVVO"): ((129.30, 35.10), (129.72, 35.66), (130.15, 37.25),
                         (130.69, 39.55), (131.25, 41.64), (131.79, 42.78),
                         (131.70, 42.89), (131.68, 42.97), (131.74, 43.01), (131.80, 43.066)),
    ("RUVVO", "CNSGH"): (*VLADIVOSTOK_EXIT, (132.31, 41.59),
                         (132.15, 39.29), (131.45, 37.31), (130.41, 35.91),
                         (129.57, 35.27), (129.29, 34.77), (129.07, 34.35),
                         (128.23, 33.58), (126.51, 32.38), (124.42, 31.27),
                         (122.80, 30.91), (122.29, 31.03)),
    ("RUVYP", "CNSGH"): ((133.0, 42.73), (132.94, 42.61), (132.83, 42.23), (132.61, 41.70),
                         (132.48, 40.64), (132.15, 39.29), (131.45, 37.31),
                         (130.75, 35.80), (130.39, 35.04), (129.96, 34.61),
                         (129.74, 34.31), (129.51, 33.94), (129.06, 33.67),
                         (128.23, 33.58), (126.51, 32.38),
                         (124.42, 31.27), (122.80, 30.91), (122.29, 31.03)),
}


# Seaward waypoints join ports inside estuaries to the offshore network.
# Every connector follows water in the local shoreline mask.
PORT_EXITS: dict[str, tuple[XY, ...]] = {
    "BRPNG": ((-48.3161, -25.5671), (-48.22, -25.61)),
    "BRSSZ": ((-46.309, -23.994), (-46.335, -24.015)),
    "CNTAC": ((121.87, 31.4), (122.38, 31.29)),
    "INIXY": ((70.079, 22.81),),
    "INNSA": ((72.88, 18.846),),
}
DARDANELLES: tuple[XY, XY] = ((26.143615, 39.992927), (26.87, 40.45))
ROUTE_VIA: dict[tuple[str, str], tuple[XY, ...]] = {
    ("TRDRC", "TRADY"): DARDANELLES[::-1],
    ("TRMAD", "TRADY"): DARDANELLES[::-1],
}

# The final waypoint of each approach starts a single arc south of the Aleutians.
# Seattle's end of the arc is west of the Strait of Juan de Fuca.
SEATTLE_OFFSHORE: XY = (-125.2, 48.45)
JAPAN_OFFSHORE: XY = (145, 34.75)
PACIFIC_APPROACHES: dict[str, tuple[XY, ...]] = {
    "CNSGH": ((129.98, 30.77), (130.75, 30.90), (131.55, 30.88), (136.25, 32.75),
              JAPAN_OFFSHORE),
    "JPNGO": ((136.91, 34.58), (137.2, 34.3), (140, 33.65), JAPAN_OFFSHORE),
    "JPOSA": ((137.2, 34.3), (140, 33.65), JAPAN_OFFSHORE),
    "RUVVO": (*VLADIVOSTOK_EXIT, (139.60, 41.42), (140.16, 41.37), (140.43, 41.50),
              (140.88, 41.62), (141.39, 41.54), (142.35, 41.50), (153, 39.8)),
}
WGS84 = Geod(ellps="WGS84")


def distance(a: XY, b: XY) -> float:
    dx = math.radians(longitude(b[0] - a[0]))
    y1, y2 = map(math.radians, (a[1], b[1]))
    h = math.sin((y2 - y1) / 2) ** 2 + math.cos(y1) * math.cos(y2) * math.sin(dx / 2) ** 2
    return 12742 * math.asin(math.sqrt(min(h, 1)))


def compact(points) -> tuple[XY, ...]:
    result: list[XY] = []
    for x, y in points:
        point = (round(longitude(x), 9), round(y, 9))
        if not result or point != result[-1]:
            result.append(point)
    return tuple(result)


def _simplify_water_path(points: tuple[XY, ...], scaled: np.ndarray, tolerance: float,
                         mask: LandMask) -> tuple[XY, ...]:
    """Drop small deviations only when their replacement chord is in water."""
    keep = {0, len(points) - 1}
    pending = [(0, len(points) - 1)]
    while pending:
        start, end = pending.pop()
        if end - start < 2:
            continue
        delta = scaled[end] - scaled[start]
        middle = scaled[start + 1:end] - scaled[start]
        squared_length = delta @ delta
        if squared_length:
            fraction = np.clip((middle @ delta) / squared_length, 0, 1)
            middle = middle - fraction[:, None] * delta
        deviations = np.linalg.norm(middle, axis=1)
        farthest = int(np.argmax(deviations))
        if deviations[farthest] > tolerance:
            split = start + 1 + farthest
        else:
            if abs(points[end][0] - points[start][0]) < 180 and mask.clear((points[start], points[end])):
                continue
            split = (start + end) // 2
        keep.add(split)
        pending.extend(((start, split), (split, end)))
    return tuple(points[index] for index in sorted(keep))


def _round_corner(a: XY, b: XY, c: XY, scale: np.ndarray, max_trim: float,
                  mask: LandMask) -> tuple[XY, ...]:
    origin = np.asarray(b)
    incoming, outgoing = origin - a, np.asarray(c) - origin
    before, after = np.linalg.norm(incoming * scale), np.linalg.norm(outgoing * scale)
    if not before or not after:
        return (b,)
    alignment = ((incoming * scale) @ (outgoing * scale)) / (before * after)
    if alignment >= 0.999 or alignment <= -0.98:
        return (b,)
    trim = min(max_trim, 0.42 * min(before, after))
    for factor in (1, 0.65, 0.35, 0.15):
        begin = origin - incoming * (trim * factor / before)
        end = origin + outgoing * (trim * factor / after)
        # A quadratic arc meets both straight segments at their tangents.
        arc = tuple(tuple((1 - t) ** 2 * begin + 2 * t * (1 - t) * origin + t * t * end)
                    for t in np.linspace(0, 1, 13))
        if mask.clear(arc):
            return arc
    return (b,)


def soften(points: tuple[XY, ...], mask: LandMask) -> tuple[XY, ...]:
    """Simplify and round a certified water path while preserving both ports."""
    if not mask.clear(points):
        raise RouteError("Геометрия маршрута пересекает сушу.")
    if len(points) < 3:
        return points
    unwrapped = unwrap(points)
    radians = math.radians((min(y for _, y in points) + max(y for _, y in points)) / 2)
    scale = np.array([max(0.15, math.cos(radians)), 1.0])
    scaled = np.asarray(unwrapped) * scale
    span = np.linalg.norm(np.ptp(scaled, axis=0))
    reduced = _simplify_water_path(unwrapped, scaled, min(0.12, span * 0.018), mask)
    result = [reduced[0]]
    for a, b, c in zip(reduced, reduced[1:], reduced[2:]):
        result.extend(_round_corner(a, b, c, scale, min(0.65, span * 0.12), mask))
    result.append(reduced[-1])
    normalized = compact(result)
    candidate = (points[0], *normalized[1:-1], points[-1])
    return candidate if mask.clear(candidate) else points


def _shorten_port_approach(points: tuple[XY, ...], mask: LandMask) -> tuple[XY, ...]:
    """Skip a harbor overshoot when a direct approach is short and clear."""
    origin = points[0]
    traveled = 0.0
    best, saved = points, 0.0
    for index, (a, b) in enumerate(zip(points, points[1:]), 1):
        traveled += distance(a, b)
        if traveled > 210:
            break
        direct = distance(origin, b)
        saving = traveled - direct
        if direct > 100 or saving < max(2, 0.12 * traveled) or saving <= saved:
            continue
        if not mask.clear((origin, b)):
            continue
        shortcut = (origin, *points[index:])
        if LineString(unwrap(shortcut)).is_simple:
            best, saved = shortcut, saving
    return best


def _finish_leg(points: tuple[XY, ...], mask: LandMask) -> tuple[XY, ...]:
    smoothed = soften(points, mask)
    outbound = _shorten_port_approach(smoothed, mask)
    shortened = _shorten_port_approach(outbound[::-1], mask)[::-1]
    if shortened == smoothed:
        return smoothed
    polished = soften(shortened, mask)
    return polished if LineString(unwrap(polished)).is_simple else shortened


def offset_return(points: tuple[XY, ...], mask: LandMask) -> tuple[XY, ...]:
    coordinates = unwrap(points)
    lengths = [0.0]
    for a, b in zip(coordinates, coordinates[1:]):
        lengths.append(lengths[-1] + distance(a, b))
    for amount in (min(lengths[-1] * 0.022, 30), min(lengths[-1] * 0.008, 10)):
        trial = [coordinates[0]]
        for i in range(len(coordinates) - 1):
            a, b = coordinates[i:i + 2]
            cos = max(0.1, math.cos(math.radians((a[1] + b[1]) / 2)))
            dx, dy = (b[0] - a[0]) * cos, b[1] - a[1]
            norm = math.hypot(dx, dy)
            for t in (0.25, 0.5, 0.75, 1):
                position = lengths[i] + t * (lengths[i + 1] - lengths[i])
                shift = amount * math.sin(math.pi * position / lengths[-1]) / 111
                trial.append((a[0] + t * (b[0] - a[0]) - shift * dy / (norm * cos),
                              a[1] + t * dy + shift * dx / norm))
        candidate = compact(trial)
        if mask.clear(candidate):
            return candidate
    return points


class RoutingEngine:
    def __init__(self, catalog: Catalog | None = None, mask: LandMask | None = None):
        self.catalog = catalog if catalog is not None else Catalog()
        self.mask = mask if mask is not None else land_mask()
        self.graph = setup_M()
        self.network_ports = {p["port"]: node for node, p in setup_P().nodes(data=True)
                              if isinstance(p.get("port"), str)}
        self._edge_clear = lru_cache(maxsize=60_000)(self.mask.clear)
        self._anchor = lru_cache(maxsize=4096)(self._find_anchor)
        self._exit = lru_cache(maxsize=4096)(self._port_exit)
        self._leg = lru_cache(maxsize=2048)(self._route_leg)
        self._extended_graph = lru_cache(maxsize=1)(self._with_canals)

    def calculate(self, spec: RouteSpec) -> ComputedRoute:
        ports = tuple(self.catalog.resolve(code) for code in spec.codes)
        display = tuple(
            replace(port, code=f"{port.code}({name})", name=f"{port.name} ({name})") if name else port
            for port, name in zip(ports, spec.terminals or ("",) * len(ports))
        )
        legs = []
        for i, (start, end) in enumerate(zip(ports, ports[1:]), 1):
            origin = self.catalog.ports[start.parent_code] if start.parent_code else start
            destination = self.catalog.ports[end.parent_code] if end.parent_code else end
            try:
                is_return = spec.split is not None and i >= spec.split
                points = ((self._anchor(origin),) if origin == destination
                          else self._leg(origin, destination, is_return))
            except RouteError as exc:
                raise RouteError(f"{start.name} → {end.name}. {exc}") from exc
            legs.append(Leg(display[i - 1], display[i], points))
        return ComputedRoute(spec, tuple(legs))

    def _find_anchor(self, port: Port) -> XY:
        if port.approach is not None and self.mask.wet(port.approach):
            return port.approach
        network = self.network_ports.get(port.code)
        exact = [point for point in (network, port.location) if point is not None]
        for point in exact:
            if self.mask.wet(point):
                return point
        if not exact:
            raise RouteError(f"Для {port.name} ({port.code}) отсутствуют координаты.")
        # Find water near the published location. Each selected anchor must have
        # an uninterrupted connector to the maritime network.
        center = exact[0]
        nearest = self._nearest_nodes(center, 20, 130)
        cos = max(0.15, math.cos(math.radians(center[1])))
        for radius in (0.5, 1, 2, 4, 8, 15, 25, 40):
            for degrees in range(0, 360, 15):
                angle = math.radians(degrees)
                point = (longitude(center[0] + radius * math.cos(angle) / (111 * cos)),
                         center[1] + radius * math.sin(angle) / 111)
                if self.mask.wet(point) and any(self.mask.clear((point, node)) for node in nearest):
                    return point
        raise RouteError(f"У {port.name} ({port.code}) не найден подтверждённый подход с воды.")

    def _nearest_nodes(self, point: XY, limit: int, maximum: float, nodes=None) -> list[XY]:
        ranked = heapq.nsmallest(limit, self.graph if nodes is None else nodes,
                                key=lambda node: distance(point, node))
        return [node for node in ranked if distance(point, node) <= maximum]

    def _route_leg(self, start: Port, end: Port, is_return: bool) -> tuple[XY, ...]:
        a, b = self._anchor(start), self._anchor(end)
        lane = CHART_LANES.get((start.code, end.code))
        if lane:
            points = compact((a, *lane, b))
            if self.mask.clear(points):
                return _finish_leg(points, self.mask)
        departure, arrival = self._exit(start), self._exit(end)
        if end.code == "USSEA" and start.code in PACIFIC_APPROACHES:
            return self._pacific_crossing(departure, PACIFIC_APPROACHES[start.code], arrival)
        if start.code == "USSEA" and end.code in PACIFIC_APPROACHES:
            return self._pacific_crossing(arrival, PACIFIC_APPROACHES[end.code], departure)[::-1]
        pair, reverse = (start.code, end.code), (end.code, start.code)
        via = ROUTE_VIA.get(pair) or ROUTE_VIA.get(reverse, ())[::-1]
        stops = (departure[-1], *via, arrival[-1])
        offshore = tuple(point for p, q in zip(stops, stops[1:]) for point in self._sail(p, q))
        points = compact((*departure, *offshore, *reversed(arrival)))
        if not self.mask.clear(points):
            raise RouteError("Не удалось построить непрерывный маршрут по воде.")
        if is_return:
            points = offset_return(points, self.mask)
        return _finish_leg(points, self.mask)

    def _port_exit(self, port: Port) -> tuple[XY, ...]:
        path = [self._anchor(port)]
        for waypoint in PORT_EXITS.get(port.code, ()):
            part = (path[-1], waypoint)
            connector = part if self.mask.clear(part) else local_detour(*part, self.mask)
            if not connector:
                raise RouteError(f"У {port.name} не удалось проверить выход к морю.")
            path.extend(connector[1:])
        return tuple(path)

    def _pacific_crossing(self, departure: tuple[XY, ...], waypoints: tuple[XY, ...],
                          arrival: tuple[XY, ...]) -> tuple[XY, ...]:
        start, end = waypoints[-1], SEATTLE_OFFSHORE
        _, _, meters = WGS84.inv(*start, *end)
        arc = (start, *WGS84.npts(*start, *end, math.ceil(meters / 35_000) - 1), end)
        if not self.mask.clear(arc):
            raise RouteError("Не удалось подтвердить тихоокеанский переход по воде.")

        western = list(departure)
        for waypoint in waypoints:
            chord = (western[-1], waypoint)
            connector = chord if self.mask.clear(chord) else self._sail(*chord)
            western.extend(connector[1:])
        eastern = (*self._sail(end, arrival[-1]), *reversed(arrival[:-1]))
        # Round the joins to the port approaches. Keep the central geodesic untouched.
        join = 8
        western = _finish_leg(compact((*western, *arc[1:join + 1])), self.mask)
        eastern = _finish_leg(compact((*arc[-join - 1:-1], *eastern)), self.mask)
        points = compact((*western, *arc[join + 1:-join - 1], *eastern))
        if not self.mask.clear(points):
            raise RouteError("Не удалось построить непрерывный маршрут по воде.")
        return points

    def _sail(self, a: XY, b: XY) -> tuple[XY, ...]:
        if a == b:
            return (a,)
        if distance(a, b) <= 300 and self.mask.clear((a, b)):
            return a, b
        result = searoute.searoute(a, b, append_orig_dest=False, M=self.graph)
        seeds = compact((a, *result["geometry"]["coordinates"], b))
        if self.mask.clear(seeds):
            points = seeds
        else:
            points = self._repair(seeds) or self._water_graph(a, b)
        if not points or not self.mask.clear(points):
            raise RouteError("Не удалось построить непрерывный маршрут по воде.")
        return points

    def _repair(self, points: tuple[XY, ...]) -> tuple[XY, ...] | None:
        wet_points = [point for point in points if self.mask.wet(point)]
        if len(wet_points) < 2:
            return None
        repaired = [wet_points[0]]
        blocked = 0
        for a, b in zip(wet_points, wet_points[1:]):
            if self.mask.clear((a, b)):
                repaired.append(b)
                continue
            blocked += 1
            # Seto Inland Sea and similar coastal routes can need several short repairs in succession.
            detour = local_detour(a, b, self.mask) if blocked <= 8 else None
            if detour is None:
                return None
            repaired.extend(detour[1:])
        return tuple(repaired)

    def _water_graph(self, a: XY, b: XY) -> tuple[XY, ...] | None:
        if a == b:
            return None
        graph = self._extended_graph().copy()
        for endpoint in (a, b):
            closest = self._nearest_nodes(endpoint, 42, 190, graph)
            graph.add_node(endpoint)
            neighbors = (node for node in closest
                         if node != endpoint and self._edge_clear(tuple(sorted((node, endpoint)))))
            for node in neighbors:
                if not graph.has_edge(endpoint, node):
                    graph.add_edge(endpoint, node)

        def cost(p, q, attributes):
            if attributes.get("passage") == "northwest" or not self._edge_clear(tuple(sorted((p, q)))):
                return None
            return distance(p, q)

        try:
            return compact(nx.astar_path(graph, a, b, heuristic=distance, weight=cost))
        except nx.NetworkXNoPath:
            return None

    def _with_canals(self):
        graph = nx.Graph(self.graph)
        start, end = DARDANELLES
        passage = local_detour(start, end, self.mask)
        if passage:
            graph.add_edges_from(zip(passage, passage[1:]))
            for endpoint in (start, end):
                graph.add_edges_from(
                    (endpoint, node) for node in self._nearest_nodes(endpoint, 24, 120)
                    if node != endpoint and self._edge_clear(tuple(sorted((endpoint, node))))
                )
        lanes = DATA / "canal_lanes.json"
        if not lanes.is_file():
            return graph
        for lines in json.loads(lanes.read_text(encoding="utf-8")).values():
            canal = nx.Graph()
            for line in lines:
                points = compact(line)
                canal.add_edges_from((a, b) for a, b in zip(points, points[1:])
                                     if self._edge_clear(tuple(sorted((a, b)))))
            graph.add_edges_from(canal.edges)
            for node, degree in canal.degree:
                if degree != 1:
                    continue
                for neighbor in self._nearest_nodes(node, 12, 65):
                    if node != neighbor and self._edge_clear(tuple(sorted((node, neighbor)))):
                        graph.add_edge(node, neighbor)
        return graph


def local_detour(a: XY, b: XY, mask: LandMask) -> tuple[XY, ...] | None:
    """Find a bounded, water-only detour for a blocked coastal segment."""
    span = distance(a, b)
    # Some coarse SeaRoute edges span 200 km near the Korean archipelago.
    # The grid below also limits the number of cells searched for a detour.
    if not 0 < span <= 220:
        return None
    end = (a[0] + longitude(b[0] - a[0]), b[1])
    cos = max(0.15, math.cos(math.radians((a[1] + b[1]) / 2)))
    vectors = [(i, j) for i in (-1, 0, 1) for j in (-1, 0, 1) if i or j]
    for step, margin in ((max(0.5, span / 35), max(4, span * 0.45)), (0.25, min(9, max(2, span / 8)))):
        dx, dy = step / (111 * cos), step / 111
        end_i, end_j = round((end[0] - a[0]) / dx), round((end[1] - a[1]) / dy)
        pad = math.ceil(margin / step)
        limits = (min(0, end_i) - pad, max(0, end_i) + pad,
                  min(0, end_j) - pad, max(0, end_j) + pad)
        if (limits[1] - limits[0] + 1) * (limits[3] - limits[2] + 1) > 24_000:
            continue
        queue = [(span, 0.0, (0, 0))]
        scores = {(0, 0): 0.0}
        parent = {}
        while queue:
            _, g, cell = heapq.heappop(queue)
            if g > scores[cell]:
                continue
            i, j = cell
            point = (a[0] + i * dx, a[1] + j * dy)
            if distance(point, b) <= step * 2 and mask.clear((point, b)):
                path = [b, point]
                while cell in parent:
                    cell = parent[cell]
                    path.append((a[0] + cell[0] * dx, a[1] + cell[1] * dy))
                return compact(reversed(path))
            for di, dj in vectors:
                u, v = neighbor = (i + di, j + dj)
                if not (limits[0] <= u <= limits[1] and limits[2] <= v <= limits[3]):
                    continue
                target = (a[0] + u * dx, a[1] + v * dy)
                cost = g + distance(point, target)
                if cost < scores.get(neighbor, math.inf) and mask.clear((point, target)):
                    scores[neighbor] = cost
                    parent[neighbor] = cell
                    heapq.heappush(queue, (cost + distance(target, b), cost, neighbor))
    return None
