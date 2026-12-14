import asyncio
from base64 import b64decode
from io import BytesIO
import json

from aiohttp import FormData
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image, ImageChops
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


def test_carrier_styles_change_the_chart_without_changing_the_route():
    async def run():
        engine = RoutingEngine()
        async with TestClient(TestServer(make_app(engine))) as client:
            response = await client.get("/routebuilder/api/styles")
            styles = await response.json()
            assert [item["id"] for item in styles] == [
                "hub", "fesco", "msc", "maersk", "cma-cgm", "cosco",
                "hapag-lloyd", "one", "evergreen", "hmm", "yang-ming", "zim",
            ]
            assert len({tuple(item["swatches"]) for item in styles}) == 12
            data = {"loop": True, "stops": [
                {"code": "CNSGH", "direction": "Eastbound"}, {"code": "KRPUS", "direction": "Eastbound"},
                {"code": "RUVVO", "direction": "Westbound"},
            ]}

            async def submit(kind, style):
                return await client.post(f"/routebuilder/api/map/{kind}",
                                         data={"route": json.dumps({**data, "style": style})})

            hub = await (await submit("preview", "hub")).json()
            maersk = await (await submit("preview", "maersk")).json()
            assert hub["png"] != maersk["png"]
            assert [track["points"] for track in hub["tracks"]] == [track["points"] for track in maersk["tracks"]]
            assert {track["color"] for track in maersk["tracks"]} == {"#007eab", "#203e5d"}
            exported = await (await submit("svg", "maersk")).read()
            assert all(text in exported for text in (b"#007eab", b"#203e5d", b"Eastbound", b"Westbound"))
            invalid = await submit("png", "unknown")
            assert invalid.status == 400
    asyncio.run(run())


def test_port_label_moves_with_its_anchor_and_png_uses_the_preview_view():
    async def run():
        engine = RoutingEngine()
        async with TestClient(TestServer(make_app(engine))) as client:
            data = {"stops": [{"code": "CNSGH"}, {"code": "KRPUS"}]}

            async def submit(kind):
                return await client.post(f"/routebuilder/api/map/{kind}", data={"route": json.dumps(data)})

            def label(preview):
                return next(item for item in preview["labels"] if item["key"] == "CNSGH")

            default = await (await submit("preview")).json()
            offset = [target - anchor for target, anchor in zip((0.55, 0.48), label(default)["anchor"])]
            data["placement"] = {"labels": {"CNSGH": offset}}
            moved = await (await submit("preview")).json()
            assert default["png"] == moved["png"]
            assert label(default)["box"] != label(moved)["box"]
            assert label(default)["anchor"] == label(moved)["anchor"]

            data["view"] = [0.9, 0.05, 0.04]
            zoomed = await (await submit("preview")).json()
            assert zoomed["viewScale"] == pytest.approx(1 / 0.9)
            assert zoomed["png"] != moved["png"]
            item = label(zoomed)
            assert item["anchor"] != label(moved)["anchor"]
            x, y, w, h = item["box"]
            ratio = ((x + w / 2) / zoomed["width"], (y + h / 2) / zoomed["height"])
            assert [a - b for a, b in zip(ratio, item["anchor"])] == pytest.approx(offset, abs=0.001)
            viewport = x, y, x + w, y + h
            background = Image.open(BytesIO(b64decode(zoomed["png"]))).convert("RGBA").crop(viewport)
            layer = Image.open(BytesIO(b64decode(item["png"]))).convert("RGBA")
            assert layer.getchannel("A").getextrema() == (0, 255)
            expected = Image.alpha_composite(background, layer).convert("RGB")
            data["view"] = zoomed["view"]
            exported = Image.open(BytesIO(await (await submit("png")).read())).convert("RGB").crop(viewport)
            assert max(high for _, high in ImageChops.difference(expected, exported).getextrema()) <= 2
            assert ImageChops.difference(exported, background.convert("RGB")).getbbox()

            data["placement"]["labels"]["CNSGH"] = [False, 0]
            assert (await submit("png")).status == 400
            data["placement"] = {}
            data["view"] = [1.5, 0, 0]
            assert (await submit("preview")).status == 400
    asyncio.run(run())


@pytest.mark.skipif("RUVYP" not in Catalog().ports, reason="Vostochny requires the full port catalog.")
def test_preview_and_export_use_manual_element_positions():
    async def run():
        engine = RoutingEngine()
        async with TestClient(TestServer(make_app(engine))) as client:
            data = {"inset": True, "stops": [{"code": code} for code in ("KRPUS", "RUVVO", "RUVYP", "CNSGH")]}
            logo = BytesIO()
            Image.new("RGB", (80, 35), "navy").save(logo, "PNG")

            async def submit(kind):
                form = FormData()
                form.add_field("route", json.dumps(data))
                form.add_field("logo", logo.getvalue(), filename="test.png", content_type="image/png")
                return await client.post(f"/routebuilder/api/map/{kind}", data=form)

            default = await (await submit("preview")).json()
            scale = default["inset"]["scale"]
            data["placement"] = {"logo": [0.20, 0.30], "inset": [0.32, 0.72, scale]}
            custom = await (await submit("preview")).json()
            assert custom["source"] == default["source"]
            for name in ("inset", "logo"):
                x, y, w, h = custom[name]["box"]
                assert (round((x + w / 2) / custom["width"], 2), round((y + h / 2) / custom["height"], 2)) == tuple(
                    data["placement"][name][:2]
                )
                assert custom[name]["png"].startswith("iVBORw")
            svg = await (await submit("svg")).read()
            assert all(marker in svg for marker in (b'map-logo', b'inset-link-0', b'inset-link-1', b'Port detail'))
            data["placement"]["logo"] = [5, 0.3]
            assert (await submit("preview")).status == 400
    asyncio.run(run())
