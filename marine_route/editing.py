from dataclasses import replace

from .model import RouteError, RouteSpec


def new_route(codes: tuple[str, ...]) -> RouteSpec:
    split = len(codes) - 1 if len(codes) > 2 and codes[0] == codes[-1] else None
    return RouteSpec("Service", codes, split)


def edit_ports(spec: RouteSpec, command: str, position: int, value: str | int | None = None) -> RouteSpec:
    stops = list(enumerate(spec.codes, 1))
    limit = len(stops) + (command == "add")
    if not 1 <= position <= limit:
        raise RouteError(f"Номер позиции должен быть от 1 до {limit}.")
    if command == "add" and isinstance(value, str):
        stops.insert(position - 1, (0, value))
    elif command == "remove":
        stops.pop(position - 1)
    elif command == "move" and isinstance(value, int):
        if not 1 <= value <= len(stops):
            raise RouteError(f"Номер новой позиции должен быть от 1 до {len(stops)}.")
        stops.insert(value - 1, stops.pop(position - 1))
    else:
        raise RouteError("Неверная команда редактирования портов.")
    split = next((i for i, (old, _) in enumerate(stops, 1)
                  if old == spec.split and 1 < i < len(stops)), None)
    return replace(spec, codes=tuple(code for _, code in stops), split=split)
