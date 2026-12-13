from dataclasses import dataclass
import re

XY = tuple[float, float]
DEFAULT_RETURN = "#607d88"
COLORS = ("#142e57", "#226b82", "#805122", "#633e82", "#36734d", "#8a4646")
RETURN_COLORS = (DEFAULT_RETURN, "#498592", "#9d704d", "#816195", "#5a876b", "#a86e6e")
DIRECTIONS = {
    "Eastbound": "#142e57", "Westbound": "#178080",
    "Southbound": "#a25129", "Northbound": "#75488e",
}


class RouteError(ValueError):
    """A user-facing error in the ports, route, or presentation settings."""


@dataclass(frozen=True)
class Port:
    code: str
    name: str
    location: XY | None
    approach: XY | None = None
    parent_code: str | None = None


@dataclass(frozen=True)
class RouteSpec:
    name: str
    codes: tuple[str, ...]
    split: int | None = None  # one-based stop shared by outbound and return
    color: str = COLORS[0]
    return_color: str = DEFAULT_RETURN
    width: float = 2.2
    inset: bool = False
    directions: tuple[str, ...] = ()
    terminals: tuple[str, ...] = ()

    def __post_init__(self):
        if not self.name.strip() or len(self.name) > 60:
            raise RouteError("Название маршрута должно содержать от 1 до 60 символов.")
        if not 2 <= len(self.codes) <= 24:
            raise RouteError("Укажите от 2 до 24 портов.")
        terminals = self.terminals or ("",) * len(self.codes)
        if len(terminals) != len(self.codes) or any(
                not isinstance(name, str) or len(name) > 60 or not name.isprintable()
                for name in terminals if name != ""):
            raise RouteError("Укажите терминалы длиной до 60 символов.")
        if self.directions and (len(self.directions) != len(self.codes) - 1
                                or any(name and name not in DIRECTIONS for name in self.directions)):
            raise RouteError("Выберите направление для каждого участка.")
        stops = tuple(zip(self.codes, terminals))
        if any(a == b for a, b in zip(stops, stops[1:])):
            raise RouteError("Один порт не может идти два раза подряд.")
        if self.split is not None and not 2 <= self.split < len(self.codes):
            raise RouteError("Номер разворота должен быть между первым и последним портами.")
        if not all(re.fullmatch(r"#[\da-fA-F]{6}", color, re.ASCII) for color in
                   (self.color, self.return_color)):
            raise RouteError("Используйте цвет в формате #RRGGBB.")
        if not 0.6 <= self.width <= 6:
            raise RouteError("Толщина линии должна быть от 0.6 до 6 пунктов.")


@dataclass(frozen=True)
class Leg:
    start: Port
    end: Port
    points: tuple[XY, ...]


@dataclass(frozen=True)
class ComputedRoute:
    spec: RouteSpec
    legs: tuple[Leg, ...]
