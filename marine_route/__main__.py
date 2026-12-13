import argparse
from dataclasses import replace
from pathlib import Path

from .editing import new_route
from .model import COLORS, RETURN_COLORS, RouteError
from .render import FORMATS, render, sanitize_logo
from .routing import RoutingEngine
from .styles import MAP_STYLES


def main():
    parser = argparse.ArgumentParser(description="Build deterministic maritime service maps.")
    parser.add_argument("routes", nargs="+", help="One quoted port sequence per route")
    parser.add_argument("-o", "--output", required=True, type=Path)
    parser.add_argument("--split", type=int, help="Turnaround stop (one-based, single route)")
    parser.add_argument("--color", help="Line color in #RRGGBB")
    parser.add_argument("--return-color")
    parser.add_argument("--width", type=float, default=2.2)
    parser.add_argument("--logo", type=Path)
    parser.add_argument("--inset", action="store_true", help="Zoom in on a group of close ports")
    parser.add_argument("--style", choices=MAP_STYLES, default="hub", help="Map palette")
    args = parser.parse_args()
    fmt = args.output.suffix.lstrip(".").lower()
    if fmt not in FORMATS:
        parser.error("output extension must be .png, .svg or .pdf")
    if len(args.routes) > 6 or (args.split is not None and len(args.routes) != 1):
        parser.error("provide up to six routes, or one route when using --split")
    try:
        engine = RoutingEngine()
        routes = []
        for i, sequence in enumerate(args.routes):
            draft = new_route(engine.catalog.sequence(sequence))
            spec = replace(draft, name=f"Service {i + 1}",
                           split=draft.split if args.split is None else args.split,
                           color=args.color or COLORS[i], width=args.width, inset=args.inset,
                           return_color=args.return_color or RETURN_COLORS[i])
            routes.append(engine.calculate(spec))
        logo = sanitize_logo(args.logo.read_bytes()) if args.logo else None
        args.output.write_bytes(render(tuple(routes), engine.mask, fmt, logo, style=MAP_STYLES[args.style]))
    except (RouteError, OSError) as exc:
        parser.exit(2, f"{exc}\n")


if __name__ == "__main__":
    main()
