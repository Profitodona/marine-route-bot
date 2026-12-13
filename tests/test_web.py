import asyncio
from io import BytesIO
import json

from aiohttp import FormData
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image
import pytest

from marine_route.model import DIRECTIONS, RouteError
from marine_route.ports import Catalog
from marine_route.render import legend_rows, port_call_labels
from marine_route.routing import RoutingEngine
from marine_route.web import make_app, match_ports, route_from_request


def test_search_returns_marine_codes_for_shan():
    catalog = Catalog()
    result = match_ports(catalog, "Shan")
    assert {"name": "Shanghai", "code": "CNSGH"} in result
    assert {"name": "Shantou", "code": "CNSTG"} in result
    assert match_ports(catalog, "CNSHA")[0]["code"] == "CNSGH"


def test_web_directions_and_terminal_names():
    engine = RoutingEngine()
    data = {"inset": True, "stops": [
        {"code": "CNSGH", "direction": "Eastbound"},
        {"code": "KRPUS", "direction": "Eastbound"},
        {"code": "RUVVO", "terminal": "Fishery", "direction": "Westbound"},
        {"code": "CNSGH"},
    ]}
    spec = route_from_request(data, engine.catalog)
    route = engine.calculate(spec)
    assert all(engine.mask.clear(leg.points) for leg in route.legs)
    rows = [(line.get_color(), " ".join(text.split())) for line, text in legend_rows(route, False)]
    assert rows == [
        (DIRECTIONS["Eastbound"], "Eastbound | Shanghai – Pusan – Vladivostok (Fishery)"),
        (DIRECTIONS["Westbound"], "Westbound | Vladivostok (Fishery) – Shanghai"),
    ]
    assert route.spec.inset
    data["stops"][2]["direction"] = "Invalid"
    with pytest.raises(RouteError):
        route_from_request(data, engine.catalog)


def test_loop_returns_to_first_stop_once():
    engine = RoutingEngine()
    shanghai = {"code": "CNSGH"}
    pusan = {"code": "KRPUS", "direction": "Westbound"}
    spec = route_from_request({"stops": [shanghai, pusan], "loop": True}, engine.catalog)
    assert spec.codes == ("CNSGH", "KRPUS", "CNSGH")
    assert spec.directions == ("", "Westbound")
    route = engine.calculate(spec)
    assert port_call_labels((route,))["CNSGH"] == "1 · Shanghai"
    assert route_from_request({"stops": [shanghai, pusan, shanghai], "loop": True}, engine.catalog) == spec


def test_web_routes_export_and_are_unlisted():
    async def run():
        engine = RoutingEngine()
        async with TestClient(TestServer(make_app(engine))) as client:
            page = await client.get("/routebuilder")
            assert page.status == 200 and "noindex" in page.headers["X-Robots-Tag"]
            assert "Создать маршрут" in await page.text()
            assert (await client.get("/")).status == 404
            assert (await client.get("/routebuilder/assets/app.js")).status == 200
            results = await client.get("/routebuilder/api/ports?q=Shan")
            assert any(item["code"] == "CNSTG" for item in await results.json())
            request = json.dumps({"stops": [{"code": "CNSGH"}, {"code": "KRPUS"}]})
            for kind, prefix in [("png", b"\x89PNG"), ("jpg", b"\xff\xd8"), ("pdf", b"%PDF"), ("svg", b"<?xml")]:
                form = FormData()
                form.add_field("route", request)
                logo = BytesIO()
                Image.new("RGBA", (30, 20), (17, 74, 94, 160)).save(logo, "PNG")
                form.add_field("logo", logo.getvalue(), filename="test.png", content_type="image/png")
                result = await client.post(f"/routebuilder/api/map/{kind}", data=form)
                assert result.status == 200, await result.read() if result.status != 200 else None
                assert (await result.read()).startswith(prefix)
            invalid = await client.post("/routebuilder/api/map/png", data={"route": "{}"})
            assert invalid.status == 400
    asyncio.run(run())
