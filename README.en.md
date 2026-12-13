# Marine Route Bot

A Telegram bot that turns a sequence of ports into schematic maritime service maps in PNG, SVG, or PDF. Port-call numbers show the sequence on the map. Parallel lines clarify shared corridors, and arrowheads repeat along longer legs. A closed route displays its starting port once as stop 1. Maps are for presentations and commercial materials. They are unsuitable for navigation.

[Документация на русском](README.md)

## Run on a server

Install Python 3.12, Docker Engine, and Docker Compose. Set up the coastlines and local environment file from the project directory.

```bash
python3.12 scripts/download_basemap.py
cp .env.example .env
chmod 600 .env
```

Set `BOT_TOKEN` to your BotFather token. Use comma-separated numeric IDs in `ALLOWED_TELEGRAM_IDS`, or set `PUBLIC_ACCESS=true` to accept anyone in private chats. Keep one polling instance per token. [BotFather](https://t.me/BotFather)

```bash
docker compose config --quiet
docker compose up -d --build
docker compose logs -f bot
```

Routes and logos live in SQLite in the `route_state` Docker volume. Long polling requires outbound HTTPS to Telegram.

## Use the bot

Send `Shanghai-Pusan-Vladivostok-Shanghai` for the bundled demo. Ports can be separated by commas, arrows, line breaks, or hyphens. Use commas when a port name contains a hyphen, and use UN/LOCODE for ambiguous names once you have imported the full catalog.

You can use a coastal city's name or combine it with its port name. `Shanghai → Xingang/Tianjin → Pusan` has three stops, and either `Xingang` or `Tianjin` resolves to the seaport `CNTXG`. The full catalog also accepts short city names such as `Nagoya` and `Jakarta`. [CMA CGM terminal directory](https://www.cma-cgm.com/assets/public/documents/Service%20Details%20Booklet_16.pdf#page=98)

| Command | Action |
|---|---|
| `/show` | List numbered ports of the current route |
| `/add 2 Busan` | Insert a port at position 2 |
| `/remove 2` and `/move 3 2` | Remove or reorder a port |
| `/split 3` | Set port 3 as the boundary between the outbound and return legs |
| `/style #142E57 2.2 #607D88` | Set the outbound color, line width in points, and return color |
| `/export svg` | Export to PNG, SVG, or PDF |
| `/terminal 3 VMTP`, `/terminal 3 off` | Set or clear the terminal for stop 3 |
| `/inset on`, `/inset off` | Show or hide a detail map for nearby ports |
| `/save Pacific Service`, `/list`, `/open 1` | Save, list, and reopen routes |
| `/map 1 2 pdf` | Combine saved routes on one map |
| `/logo` | Reply with a PNG/JPEG logo up to 5 MB, or upload it with the caption `/logo` |
| `/clearlogo` | Remove the logo from future maps |

Use `/help` for all commands. You can save the current draft again under the same name to update a saved route.

## Use the mapping engine locally

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python scripts/download_basemap.py
python -m pytest -q
python -m marine_route "Shanghai-Pusan-Vladivostok-Shanghai" -o sample.png
```

On Windows, use `py -3.12 -m venv .venv` and run Python through `.venv/Scripts/python.exe`. The CLI accepts `--split`, `--color`, `--return-color`, `--width`, `--logo`, and `--inset`.

Qualify a port call with the terminal in parentheses, for example `Pusan → Vladivostok (VMTP) → Shanghai`. Vladivostok supports VMTP, Sollers, and Fish Port. `St. Petersburg (FCT)` is available with the full catalog. The terminal is saved with the route and shown on the parent port's water approach. [Rosgranstroy](https://www.rosgranstroy.ru/checkpoints/60) · [Global Ports](https://www.globalports.com/en/terminals/first-container-terminal/)

The detail map setting is saved with the route. An inset appears when ports are close and there is room without covering routes, labels, the legend, or the logo.

## Routing and data

- SeaRoute proposes paths. The engine removes small zigzags, rounds corners, and trims harbor overshoots where there is a clear passage. Nearby tracks can share a short approach to the same port when they would otherwise form a small loop. Shapely checks the final lines against the shoreline. Cartopy and Matplotlib handle map projection and rendering. [SeaRoute](https://pypi.org/project/searoute/1.4.3/)
- The base shoreline uses Natural Earth 1:10m Land, Minor Islands, and Admin 0 Boundary Lines. The downloader checks the archive checksums. [Natural Earth](https://www.naturalearthdata.com/downloads/10m-physical-vectors/)
- The repository includes a demo catalog for Shanghai, Pusan, Vladivostok, and Tianjin. To use the full catalog, obtain a UN/LOCODE archive on the provider's terms and run `python scripts/import_locode.py unlocode-latest.zip data/ports.csv`. [UNECE publications](https://unlocode.unece.org/publications/) · [Terms of use](https://unlocode.unece.org/terms/)
- Optional Suez and Panama Canal water areas and lane centerlines use OpenStreetMap data © OpenStreetMap contributors, ODbL. Install `osmium` and run `python scripts/import_canal_water.py --suez egypt.osm.pbf --panama panama.osm.pbf data/canal_water.geojson --lanes data/canal_lanes.json` with Geofabrik extracts. Tests requiring full port and canal data are skipped when the files are absent. [OpenStreetMap copyright](https://www.openstreetmap.org/copyright) · [Egypt](https://download.geofabrik.de/africa/egypt.html) · [Panama](https://download.geofabrik.de/central-america/panama.html)

## Web editor

With the map data installed, start the editor using `docker compose -f compose.web.yaml up -d --build` and open `http://127.0.0.1:18765/routebuilder`. To serve it over HTTPS, proxy the exact `/routebuilder` path and `/routebuilder/*` to this service. The page carries a no-index directive and can be opened by anyone with the link.

Each direction applies from its stop to the next one. The round-trip option adds a return to the first port. A manually entered terminal appears on the stop label, using the catalog's port approach for the route. The editor supports a logo, a detail inset, and PNG, JPG, PDF, and SVG exports.

Choose a map style in the appearance settings. Presets cover HUB Shipping, FESCO and the ten largest container carriers by fleet capacity. The presets change the map, route and legend colors. Upload the logo separately. The CLI accepts `--style fesco`, for example. [Alphaliner ranking](https://alphaliner.axsmarine.com/PublicTop100/)

Use the drag handles to reorder port calls, the plus button to insert a stop between rows, and the trash icon to delete one. To reorder with the keyboard, focus a handle and press Up or Down.

Drag the inset and logo in the preview to position them for export. Dashed lines link the inset to the highlighted area. Use automatic placement to restore the initial layout.

Click a route to show its bend handles. Drag a handle or choose Straighten bend. Port markers stay fixed and the revised line is checked against the land mask. You can undo the most recent line edit.

## Planned

Natural-language editing alongside the existing slash commands.

- “Add Ningbo between Shanghai and Pusan.”
- “Remove Ningbo” or “Zoom in a little.”
- “Show two routes on the same map.”
- “Name the outbound leg Eastbound and the return leg Westbound. Use a different color for each.”
