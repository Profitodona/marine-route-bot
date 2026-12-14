from base64 import b64encode
from io import BytesIO
from itertools import groupby
import math
from textwrap import fill
import warnings

import cartopy.crs as ccrs
import matplotlib
from matplotlib.backends.backend_agg import FigureCanvasAgg, RendererAgg
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.offsetbox import AnnotationBbox, OffsetImage
from matplotlib.transforms import Bbox
import numpy as np
from PIL import Image, UnidentifiedImageError
from shapely import get_parts, segmentize, union_all
from shapely.geometry import LineString, MultiPolygon, Point, box

from .arrows import Track, place_arrows
from .geography import LandMask, longitude, wrapped_lines
from .insets import centered_frame, inset_guides, inset_layout
from .lanes import adjust_tracks, bend_points, separate_tracks
from .model import ComputedRoute, RouteError
from .styles import HUB_STYLE, MapStyle

FORMATS = ("png", "svg", "pdf")


def sanitize_logo(contents: bytes) -> bytes:
    if len(contents) > 5_000_000:
        raise RouteError("Размер логотипа превышает 5 МБ.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(contents), formats=("PNG", "JPEG")) as image:
                if image.width * image.height > 8_000_000:
                    raise RouteError("Логотип слишком большой. Максимум — 8 Мп.")
                image.thumbnail((600, 240))
                output = BytesIO()
                image.convert("RGBA").save(output, format="PNG")
                return output.getvalue()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError,
            Image.DecompressionBombWarning) as exc:
        raise RouteError("Логотип должен быть изображением PNG или JPEG.") from exc


def extent(routes: tuple[ComputedRoute, ...]):
    points = [point for route in routes for leg in route.legs for point in leg.points]
    xs = sorted({x % 360 for x, _ in points})
    gaps = [b - a for a, b in zip(xs, (*xs[1:], xs[0] + 360))]
    gap = max(range(len(gaps)), key=gaps.__getitem__)
    width = max(360 - gaps[gap], 0.1)
    center = longitude(xs[(gap + 1) % len(xs)] + width / 2)
    south, north = min(y for _, y in points), max(y for _, y in points)
    middle = (north + south) / 2
    ratio = max(0.35, math.cos(math.radians(middle)))
    height = max(0.25, north - south)
    height = min(180, max(height * 1.31, width * 1.16 * ratio / 1.6))
    west_east = min(180, max(width * 0.58, height * 0.8 / ratio))
    bottom = max(-90, min(90 - height, middle - height / 2))
    return center, (-west_east, west_east, bottom, bottom + height), 1 / ratio


def adjust_view(routes, center, limits, view):
    zoom, shift_x, shift_y = view
    west, east, south, north = limits
    width, height = east - west, north - south
    xs, ys = zip(*((longitude(x - center), y) for route in routes
                   for leg in route.legs for x, y in leg.points))
    # Keep the entire route in view even after a zoom or pan.
    scale = max(1 / zoom, (max(xs) - min(xs)) / (0.96 * width), (max(ys) - min(ys)) / (0.96 * height))
    scale = min(scale, 360 / width, 180 / height)

    def axis(low, high, world, half, wanted):
        margin = min(half * 0.04, max(0, half - (high - low) / 2))
        first = max(-world + half, high - half + margin)
        last = min(world - half, low + half - margin)
        return min(max(wanted, first), last)

    mid_y = (south + north) / 2
    half_x, half_y = width * scale / 2, height * scale / 2
    x = axis(min(xs), max(xs), 180, half_x, shift_x * width)
    y = axis(min(ys), max(ys), 90, half_y, mid_y + shift_y * height)
    return (x - half_x, x + half_x, y - half_y, y + half_y), (zoom, x / width, (y - mid_y) / height)


def legend_rows(route: ComputedRoute, multiple: bool, style=HUB_STYLE):
    legs, spec = route.legs, route.spec
    names = (legs[0].start.name, *(leg.end.name for leg in legs))
    prefix = f"{spec.name}  |  " if multiple else ""
    if any(spec.directions):
        labels = {}
        for direction, segments in groupby(enumerate(spec.directions), key=lambda entry: entry[1]):
            indices = [index for index, _ in segments]
            labels.setdefault(direction, []).append(" – ".join(names[indices[0]:indices[-1] + 2]))
        for direction, runs in labels.items():
            label = prefix + (direction or "Route") + "  |  " + " / ".join(runs)
            yield Line2D([], [], color=style.direction_color(direction, spec), lw=spec.width), fill(
                label, width=106, break_on_hyphens=False)
        return
    primary, returning = style.route_colors(spec)
    if spec.split is None:
        groups = [(primary, prefix, names)]
    else:
        groups = [(primary, prefix + "Outbound  |  ", names[:spec.split]),
                  (returning, prefix + "Return  |  ", names[spec.split - 1:])]
    for color, label, ports in groups:
        text = fill(label + " – ".join(ports), width=106, break_on_hyphens=False)
        yield Line2D([], [], color=color, lw=spec.width), text


def port_call_labels(routes: tuple[ComputedRoute, ...]) -> dict[str, str]:
    calls = {}
    for i, route in enumerate(routes):
        prefix = chr(ord("A") + i) if len(routes) > 1 else ""
        stops = (route.legs[0].start, *(leg.end for leg in route.legs))
        if stops[-1].code == stops[0].code:
            stops = stops[:-1]
        for number, port in enumerate(stops, 1):
            _, visits = calls.setdefault(port.code, (port.name, []))
            visits.append(f"{prefix}{number}")
    return {code: f"{', '.join(visits)} · {name}" for code, (name, visits) in calls.items()}


def annotate_ports(ax, renderer, ports, occupied, tracks, fontsize=11, style=HUB_STYLE):
    positions = [(-10, -9), (10, 9), (-10, 9), (10, -9), (0, 15), (0, -16)]
    labels = {}
    for code, (name, x, y) in ports.items():
        point = ax.transData.transform((x, y))
        inward = -1 if point[0] > ax.bbox.x0 + ax.bbox.width / 2 else 1
        nearby = sorted(positions, key=lambda offset: offset[0] * inward < 0)
        # Try both sides of the marker before increasing the label distance.
        candidates = ((dx * scale, dy * scale) for scale in (1, 2, 3.4) for dx, dy in nearby)
        for dx, dy in candidates:
            text = ax.annotate(name, (x, y), xytext=(dx, dy), textcoords="offset points",
                               ha="right" if dx < 0 else "left" if dx > 0 else "center",
                               va="top" if dy < 0 else "bottom", color=style.text,
                               fontsize=fontsize, zorder=7, parse_math=False)
            bounds = text.get_window_extent(renderer).expanded(1.08, 1.15)
            footprint = box(bounds.x0 - 3, bounds.y0 - 3, bounds.x1 + 3, bounds.y1 + 3)
            if (ax.bbox.contains(bounds.x0, bounds.y0) and ax.bbox.contains(bounds.x1, bounds.y1)
                    and not any(bounds.overlaps(other) for other in occupied)
                    and not any(track.intersects(footprint) for track in tracks)):
                occupied.append(bounds)
                break
            text.remove()
        else:
            # Keep the location identifiable when the port cluster is very dense.
            text = ax.annotate(name, (x, y), xytext=(5, 5), textcoords="offset points",
                               fontsize=7, color=style.text, zorder=7, clip_on=True, parse_math=False,
                               bbox={"facecolor": style.panel, "edgecolor": "none", "alpha": 0.8, "pad": 1})
        labels[code] = text
    return labels


def draw_basemap(ax, land, borders, water, geographic, style):
    ax.spines["geo"].set_visible(False)
    ax.add_geometries(land, geographic, facecolor=style.land, edgecolor=style.coast,
                      linewidth=0.42, zorder=1)
    ax.add_geometries(borders, geographic, facecolor="none", edgecolor=style.coast,
                      linewidth=0.41, zorder=2)
    if len(water):
        ax.add_geometries(water, geographic, facecolor=style.water, edgecolor="none", zorder=3)


def draw_routes(ax, tracks, ports, style):
    from_screen = ax.transData.inverted()
    for track in tracks:
        line = from_screen.transform(np.asarray(track.line.coords))
        ax.plot(*line.T, color=track.color, lw=track.width, solid_capstyle="round",
                solid_joinstyle="round", zorder=4)
    ax.scatter([x for _, x, _ in ports.values()], [y for _, _, y in ports.values()],
               s=style.marker_size, color=style.port, edgecolor=style.panel, linewidths=0.8, zorder=6)


def draw_annotations(ax, renderer, ports, tracks, mask, center, occupied, style, fontsize=11):
    for _, x, y in ports.values():
        u, v = ax.transData.transform((x, y))
        occupied.append(Bbox.from_extents(u - 8, v - 8, u + 8, v + 8))
    place_arrows(ax, tracks, mask, center, occupied)
    return annotate_ports(ax, renderer, ports, occupied, [track.line for track in tracks], fontsize, style)


def draw_inset(ax, renderer, tracks, ports, occupied, basemap, mask, center, style, position=None):
    figure = ax.figure
    markers = tuple(tuple(ax.transData.transform((x, y))) for _, x, y in ports.values())
    layout = inset_layout(ax.bbox, markers, occupied, [track.line for track in tracks], position)
    if layout is None:
        return
    source, frame = layout
    inverse = ax.transData.inverted()
    bounds = inverse.transform_bbox(source)
    reserved = union_all([box(*item.extents) for item in occupied if item.overlaps(source)])
    outline = box(*source.extents).boundary.difference(reserved)
    for edge in get_parts(outline):
        if not edge.is_empty:
            ax.plot(*inverse.transform(edge.coords).T, color=style.guide, lw=0.8,
                    linestyle=(0, (3, 3)), zorder=3.5)
    detail = figure.add_axes(figure.transFigure.inverted().transform_bbox(frame).bounds,
                             projection=ax.projection, facecolor=style.water, zorder=10, label="port-detail")
    detail.set_xlim(bounds.x0, bounds.x1)
    detail.set_ylim(bounds.y0, bounds.y1)
    detail.set_aspect("auto")
    draw_basemap(detail, *basemap, style)
    detail.spines["geo"].set_visible(True)
    detail.spines["geo"].set_edgecolor(style.guide)
    detail.spines["geo"].set_linewidth(1)
    title = detail.text(0.035, 0.95, "Port detail", transform=detail.transAxes,
                        va="top", fontsize=8, fontweight="medium", color=style.text, zorder=8,
                        bbox={"facecolor": style.panel, "edgecolor": "none", "alpha": 0.92, "pad": 2})
    visible = box(*bounds.extents)
    inside = {code: port for code, port in ports.items() if bounds.contains(*port[1:])}
    cropped = []
    for track in tracks:
        data_line = LineString(inverse.transform(np.asarray(track.line.coords)))
        for part in get_parts(data_line.intersection(visible)):
            if not isinstance(part, LineString) or part.is_empty:
                continue
            coords = part.coords[:]
            if data_line.project(Point(coords[0])) > data_line.project(Point(coords[-1])):
                coords.reverse()
            cropped.append(Track(LineString(detail.transData.transform(coords)),
                                 track.color, track.width * 0.85))
    draw_routes(detail, cropped, inside, style)
    draw_annotations(detail, renderer, inside, cropped, mask, center,
                     [title.get_window_extent(renderer).padded(4)], style, fontsize=8.5)
    return source, frame, detail


def figure_point(figure, position):
    return (position[0] * figure.bbox.width, (1 - position[1]) * figure.bbox.height)


def move_port_labels(ax, renderer, labels, placements):
    pixels_per_point = renderer.points_to_pixels(1)
    for code, position in placements.items():
        if code not in labels:
            continue
        text = labels[code]
        bounds = text.get_window_extent(renderer).padded(3)
        u, v = ax.transData.transform(text.xy)
        dx, dy = position
        figure = ax.figure.bbox
        target = centered_frame(ax.bbox, bounds.width, bounds.height,
                                (u + dx * figure.width, v - dy * figure.height), margin=7)
        x, y = text.get_position()
        text.set_position((x + (target.x0 - bounds.x0) / pixels_per_point,
                           y + (target.y0 - bounds.y0) / pixels_per_point))


def preview_layers(canvas, ax, mark, inset, tracks, labels, view, style):
    """Return one clean map plus the movable elements for the browser preview."""
    width, height = canvas.get_width_height()

    def rect(bbox):
        return [float(bbox.x0), float(height - bbox.y1), float(bbox.width), float(bbox.height)]

    def crop(buffer, bbox):
        x, y, w, h = rect(bbox)
        edges = math.floor(x), math.floor(y), math.ceil(x + w), math.ceil(y + h)
        with Image.fromarray(np.asarray(buffer)) as image:
            output = BytesIO()
            image.crop(edges).save(output, "PNG")
        left, top, right, bottom = edges
        return {"box": [left, top, right - left, bottom - top],
                "png": b64encode(output.getvalue()).decode("ascii")}

    def capture(artist, bbox):
        artist.set_visible(True)
        canvas.draw()
        layer = crop(canvas.buffer_rgba(), bbox)
        artist.set_visible(False)
        return layer

    text_renderer = RendererAgg(width, height, canvas.figure.dpi)
    label_layers = []
    for code, text in labels.items():
        text_renderer.clear()
        text.draw(text_renderer)
        layer = crop(text_renderer.buffer_rgba(), text.get_window_extent(text_renderer).padded(3))
        u, v = ax.transData.transform(text.xy)
        label_layers.append({"key": code, "text": text.get_text(),
                             "anchor": [float(u) / width, 1 - float(v) / height], **layer})
        text.set_visible(False)

    source, frame, detail = inset or (None, None, None)
    if detail is not None:
        detail.set_visible(False)
    if mark is not None:
        mark.set_visible(False)
    output = BytesIO()
    canvas.print_png(output)
    result = {"width": width, "height": height, "map": rect(ax.bbox), "labels": label_layers, "view": view,
              "guide": style.guide, "png": b64encode(output.getvalue()).decode("ascii")}
    result["tracks"] = [
        {"points": [(round(x, 2), round(height - y, 2)) for x, y in segmentize(track.line, 7).coords],
         "bends": [(round(float(x), 2), round(float(height - y), 2), along / track.line.length)
                   for along, (x, y) in bend_points(track.line)],
         "color": track.color}
        for track in tracks
    ]
    if mark is not None:
        result["logo"] = capture(mark, mark.get_window_extent(canvas.get_renderer()))
    if detail is not None:
        result["inset"] = capture(detail, frame.padded(1))
        result["inset"]["scale"] = round(frame.width / (0.235 * ax.bbox.width), 2)
        result["source"] = rect(source)
    return result


def render(routes: tuple[ComputedRoute, ...], mask: LandMask, fmt="png", logo: bytes | None = None,
           *, style: MapStyle = HUB_STYLE, placement=None, line_edits=(), view=(1, 0, 0), interactive=False):
    if fmt not in FORMATS or not routes:
        raise RouteError("Укажите маршрут и один из форматов PNG, SVG, PDF.")
    center, original_limits, aspect = extent(routes)
    limits = original_limits
    if view != (1, 0, 0):
        limits, view = adjust_view(routes, center, limits, view)
    west, east, south, north = limits
    slabs = [(max(-180, center + west + offset), min(180, center + east + offset))
             for offset in (-360, 0, 360)]
    visible = (box(-180, south, 180, north) if east - west >= 360 else
               MultiPolygon([box(left, south, right, north) for left, right in slabs if left < right]))
    land = mask.tree.geometries[mask.tree.query(visible)]
    water = mask.water_tree.geometries[mask.water_tree.query(visible)]
    rows = [row for route in routes for row in legend_rows(route, len(routes) > 1, style)]
    handles, labels = zip(*rows)
    legend_font = 10 if len(rows) < 7 else 8.5
    label_lines = sum(label.count("\n") + 1 for label in labels)
    legend_height = (1.35 * label_lines + 0.65 * (len(rows) - 1) + 2.8) * legend_font / 72
    panel = legend_height if legend_height > 1.65 else 0
    figure_height = 8 + panel
    placement = placement or {}
    with matplotlib.rc_context({"path.simplify": False, "svg.fonttype": "path",
                                "pdf.fonttype": 42, "text.parse_math": False}):
        figure = Figure(figsize=(12.8, figure_height), dpi=160, facecolor=style.panel)
        canvas = FigureCanvasAgg(figure)
        shifted = ccrs.PlateCarree(central_longitude=center)
        geographic = ccrs.PlateCarree()
        ax = figure.add_axes((0, panel / figure_height, 1, 8 / figure_height),
                             projection=shifted, facecolor=style.water)
        ax.set_xlim(original_limits[:2])
        ax.set_ylim(original_limits[2:])
        ax.set_aspect(aspect, adjustable="box")
        ax.apply_aspect()
        borders = [border for border in mask.boundaries if visible.intersects(border)]
        basemap = (land, borders, water, geographic)
        tracks = []
        ports = {}
        labels_by_port = port_call_labels(routes)
        for route in routes:
            spec = route.spec
            primary, return_color = style.route_colors(spec)
            for i, leg in enumerate(route.legs, 1):
                returning = spec.split is not None and i >= spec.split
                color = (style.direction_color(spec.directions[i - 1], spec) if any(spec.directions)
                         else return_color if returning else primary)
                for line in wrapped_lines(leg.points, center):
                    screen = LineString(ax.transData.transform(np.asarray(line.coords)))
                    tracks.append(Track(screen, color, spec.width))
                for port, (x, y) in ((leg.start, leg.points[0]), (leg.end, leg.points[-1])):
                    ports[port.code] = labels_by_port[port.code], longitude(x - center), y
        inverse = ax.transData.inverted().frozen()
        tracks = separate_tracks(tracks, inverse, mask, center)
        if line_edits:
            tracks = adjust_tracks(tracks, line_edits, inverse, mask, center,
                                   *canvas.get_width_height())
        if limits != original_limits:
            ax.set_xlim(limits[:2])
            ax.set_ylim(limits[2:])
            ax.apply_aspect()
            to_view = inverse + ax.transData
            tracks = [Track(LineString(to_view.transform(track.line.coords)), track.color, track.width)
                      for track in tracks]
        draw_basemap(ax, *basemap, style)
        draw_routes(ax, tracks, ports, style)

        options = dict(loc="upper left", facecolor=style.panel, edgecolor="none", framealpha=0.94,
                       fontsize=legend_font, borderpad=0.9, labelspacing=0.65, handlelength=3.0,
                       labelcolor=style.text)
        if panel:
            legend = figure.legend(handles, labels, bbox_to_anchor=(0.035, panel / figure_height), **options)
        else:
            legend = ax.legend(handles, labels, bbox_to_anchor=(0.035, 0.965), **options)
        credit = "Natural Earth"
        if len(water):
            credit += "  •  © OpenStreetMap contributors"
        footer = ax.text(0.025, 0.025, credit + "  •  Schematic service map · Not for navigation",
                         transform=ax.transAxes, fontsize=7.5, color=style.guide, zorder=8,
                         bbox={"facecolor": style.panel, "edgecolor": "none", "alpha": 0.84, "pad": 3})
        mark = None
        if logo:
            with Image.open(BytesIO(logo)) as image:
                size = min(140 / image.width, 48 / image.height)
                source = OffsetImage(np.array(image.convert("RGBA")), zoom=size)
            center_logo = ax.transAxes.inverted().transform(figure_point(figure, placement["logo"])) if "logo" in placement else None
            mark = AnnotationBbox(source, center_logo if center_logo is not None else (0.965, 0.955),
                                  xycoords="axes fraction",
                                  box_alignment=(0.5, 0.5) if center_logo is not None else (1, 1),
                                  pad=0.35, zorder=9,
                                  bboxprops={"facecolor": "white", "edgecolor": "none"})
            mark.set_gid("map-logo")
            ax.add_artist(mark)

        canvas.draw()
        renderer = canvas.get_renderer()
        if mark is not None and "logo" in placement:
            bounds = mark.get_window_extent(renderer)
            frame = centered_frame(ax.bbox, bounds.width, bounds.height, figure_point(figure, placement["logo"]))
            position = (frame.x0 + frame.width / 2, frame.y0 + frame.height / 2)
            mark.xy = mark.xybox = tuple(ax.transAxes.inverted().transform(position))
            mark.update_positions(renderer)
        occupied = [item.get_window_extent(renderer) for item in (legend, footer, mark) if item is not None]
        labels = draw_annotations(ax, renderer, ports, tracks, mask, center, occupied, style)
        move_port_labels(ax, renderer, labels, placement.get("labels", {}))
        inset = None
        if any(route.spec.inset for route in routes):
            position = placement.get("inset")
            anchor = (*figure_point(figure, position), position[2]) if position else None
            inset = draw_inset(ax, renderer, tracks, ports, occupied, basemap, mask, center, style, anchor)
        if interactive:
            result = preview_layers(canvas, ax, mark, inset, tracks, labels, view, style)
            result["viewScale"] = (east - west) / (original_limits[1] - original_limits[0])
            figure.clear()
            return result
        if inset is not None:
            source, frame, _ = inset
            for index, edge in enumerate(inset_guides(source, frame)):
                xy = ax.transData.inverted().transform(edge)
                ax.plot(*xy.T, color=style.guide, lw=0.85, linestyle=(0, (3, 3)),
                        zorder=3.5, gid=f"inset-link-{index}")

        output = BytesIO()
        figure.savefig(output, format=fmt)
        figure.clear()
        return output.getvalue()
