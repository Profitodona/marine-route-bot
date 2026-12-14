import asyncio
from io import BytesIO
import json
import logging
from pathlib import Path

from aiohttp import web
from PIL import Image

from .model import RouteError, RouteSpec
from .ports import Catalog, key
from .render import render, sanitize_logo
from .routing import RoutingEngine
from .styles import HUB_STYLE, MAP_STYLES

ROOT = "/routebuilder"
ASSETS = Path(__file__).with_name("web_assets")
TYPES = {"png": "image/png", "jpg": "image/jpeg", "pdf": "application/pdf", "svg": "image/svg+xml"}
LOG = logging.getLogger(__name__)


def match_ports(catalog: Catalog, query: str) -> list:
    needle = key(query)
    if len(needle) < 2:
        return []
    matched = {}
    for alias, codes in catalog.index.items():
        if not alias.startswith(needle):
            continue
        for code in codes:
            port = catalog.ports[code]
            name, code_key = key(port.name), key(code)
            rank = (0 if needle in (name, code_key) else 1 if name.startswith(needle) else 2,
                    port.parent_code is not None, len(port.name), port.name, port.code)
            matched[code] = rank
    try:
        exact = catalog.resolve(query)
    except RouteError:
        pass
    else:
        matched[exact.code] = (-1, False, 0, exact.name, exact.code)
    return [{"name": catalog.ports[code].name, "code": code}
            for code in sorted(matched, key=matched.__getitem__)[:9]]


def route_from_request(data, catalog: Catalog) -> RouteSpec:
    if not isinstance(data, dict) or not isinstance(data.get("stops"), list):
        raise RouteError("Укажите список портов.")
    stops = data["stops"]
    if not 2 <= len(stops) <= 24:
        raise RouteError("Укажите от 2 до 24 портов.")
    codes, terminals, directions = [], [], []
    for index, stop in enumerate(stops, 1):
        if not isinstance(stop, dict):
            raise RouteError(f"Проверьте остановку {index}.")
        code = stop.get("code", "")
        terminal = stop.get("terminal", "")
        direction = stop.get("direction", "")
        if not isinstance(code, str) or not isinstance(terminal, str) or not isinstance(direction, str):
            raise RouteError(f"Проверьте остановку {index}.")
        if code not in catalog.ports:
            raise RouteError(f"Выберите порт {index} из подсказок.")
        codes.append(code)
        terminals.append(terminal.strip())
        directions.append(direction)
    inset, loop = data.get("inset", False), data.get("loop", False)
    if not isinstance(inset, bool) or not isinstance(loop, bool):
        raise RouteError("Проверьте настройки маршрута.")
    if loop and (codes[0], terminals[0]) != (codes[-1], terminals[-1]):
        if len(codes) == 24:
            raise RouteError("Для кольцевого маршрута укажите до 23 остановок, чтобы добавить возврат.")
        codes.append(codes[0])
        terminals.append(terminals[0])
        directions.append("")
    split = len(codes) - 1 if len(codes) > 2 and (codes[0], terminals[0]) == (codes[-1], terminals[-1]) else None
    return RouteSpec("Service", tuple(codes), split=None if any(directions[:-1]) else split, inset=inset,
                     directions=tuple(directions[:-1]), terminals=tuple(terminals))


def map_placement(data):
    placement = data.get("placement", {})
    if not isinstance(placement, dict) or set(placement) - {"logo", "inset", "labels"}:
        raise RouteError("Проверьте размещение элементов карты.")

    def valid(position, size, minimum=0):
        return (isinstance(position, list) and len(position) == size
                and all(type(value) in (int, float) and minimum <= value <= 1 for value in position))

    for name in ("logo", "inset"):
        if name not in placement:
            continue
        position = placement[name]
        if (not valid(position, 3 if name == "inset" else 2)
                or (name == "inset" and position[2] not in (0.85, 1))):
            raise RouteError("Укажите положение элементов внутри карты.")
    labels = placement.get("labels", {})
    if (not isinstance(labels, dict) or len(labels) > 24
            or any(not 1 <= len(code) <= 80 or not valid(position, 2, -1) for code, position in labels.items())):
        raise RouteError("Проверьте положение подписей портов.")
    return placement


def map_view(data):
    view = data.get("view", [1, 0, 0])
    if (not isinstance(view, list) or len(view) != 3 or any(type(value) not in (int, float) for value in view)
            or not 0.8 <= view[0] <= 1.2 or any(not -0.5 <= shift <= 0.5 for shift in view[1:])):
        raise RouteError("Проверьте масштаб и центр карты.")
    return tuple(view)


def map_line_edits(data):
    edits = data.get("lineEdits", [])
    if not isinstance(edits, list) or len(edits) > 24:
        raise RouteError("На одной карте можно сохранить до 24 правок линий.")
    for edit in edits:
        if (not isinstance(edit, list) or len(edit) not in (4, 5) or type(edit[0]) is not int
                or not 0 <= edit[0] < 128 or any(type(value) not in (int, float) for value in edit[1:4])
                or not 0 <= edit[1] <= 1 or any(not -1 <= value <= 1 for value in edit[2:4])
                or (len(edit) == 5 and edit[4] not in ("smooth", "straighten"))
                or (len(edit) == 5 and edit[4] == "straighten" and edit[2:4] != [0, 0])):
            raise RouteError("Проверьте положение исправленного участка.")
    return edits


def make_map(engine, spec, kind, logo, placement, line_edits=(), *, style=HUB_STYLE, view=(1, 0, 0)):
    if logo:
        logo = sanitize_logo(logo)
    computed = engine.calculate(spec)
    raw = render((computed,), engine.mask, "png" if kind in ("jpg", "preview") else kind, logo,
                 style=style, placement=placement, line_edits=line_edits, view=view, interactive=kind == "preview")
    if kind != "jpg":
        return raw
    output = BytesIO()
    with Image.open(BytesIO(raw)) as image:
        image.convert("RGB").save(output, "JPEG", quality=94, subsampling=0)
    return output.getvalue()


def make_app(engine):
    gate = asyncio.Lock()
    app = web.Application(client_max_size=5_100_000)

    async def links_only(request, response):
        response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' blob: data:; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )

    app.on_response_prepare.append(links_only)

    async def page(request):
        return web.FileResponse(ASSETS / "index.html", headers={"Cache-Control": "no-cache"})

    async def asset(request):
        return web.FileResponse(ASSETS / request.match_info["name"], headers={"Cache-Control": "no-cache"})

    async def ports(request):
        return web.json_response(match_ports(engine.catalog, request.query.get("q", "")[:60]))

    async def styles(request):
        return web.json_response([
            {"id": key, "name": label.name, "swatches": label.swatches()}
            for key, label in MAP_STYLES.items()
        ])

    async def create(request):
        if request.headers.get("Sec-Fetch-Site") == "cross-site":
            raise web.HTTPForbidden()
        kind = request.match_info["kind"]
        if kind not in TYPES and kind != "preview":
            raise web.HTTPNotFound()
        if gate.locked():
            return web.json_response({"error": "Карта уже строится. Повторите через несколько секунд."},
                                     status=429, headers={"Retry-After": "3"})
        try:
            form = await request.post()
            data = json.loads(form.get("route", ""))
            spec = route_from_request(data, engine.catalog)
            placement = map_placement(data)
            view = map_view(data)
            line_edits = map_line_edits(data)
            style_id = data.get("style", "hub")
            if not isinstance(style_id, str) or style_id not in MAP_STYLES:
                raise RouteError("Выберите стиль карты из списка.")
            style = MAP_STYLES[style_id]
            upload = form.get("logo")
            logo = upload.file.read(5_000_001) if isinstance(upload, web.FileField) else None
        except (ValueError, TypeError) as exc:
            message = str(exc) if isinstance(exc, RouteError) else "Проверьте данные маршрута."
            return web.json_response({"error": message}, status=400)
        if gate.locked():
            return web.json_response({"error": "Карта уже строится. Повторите через несколько секунд."},
                                     status=429, headers={"Retry-After": "3"})
        async with gate:
            try:
                body = await asyncio.to_thread(make_map, engine, spec, kind, logo, placement, line_edits,
                                               style=style, view=view)
            except RouteError as exc:
                return web.json_response({"error": str(exc)}, status=422)
            except Exception:
                LOG.exception("Map rendering failed")
                return web.json_response({"error": "Не удалось создать карту. Попробуйте ещё раз."}, status=500)
        if kind == "preview":
            return web.json_response(body, headers={"Cache-Control": "no-store"})
        return web.Response(body=body, content_type=TYPES[kind], headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="routebuilder.{kind}"',
        })

    app.router.add_get(ROOT, page)
    app.router.add_get(ROOT + "/", page)
    app.router.add_get(ROOT + r"/assets/{name:style\.css|app\.js|placement\.js|example\.png}", asset)
    app.router.add_get(ROOT + "/api/ports", ports)
    app.router.add_get(ROOT + "/api/styles", styles)
    app.router.add_post(ROOT + "/api/map/{kind}", create)
    return app


if __name__ == "__main__":
    web.run_app(make_app(RoutingEngine()), host="0.0.0.0", port=8080, access_log=None)
