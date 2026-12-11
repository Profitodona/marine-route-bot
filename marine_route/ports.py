import csv
from collections import defaultdict
from pathlib import Path
import re
import unicodedata

from .model import Port, RouteError

DATA = Path(__file__).resolve().parents[1] / "data"
PREFERRED_NAMES = {"shanghai": "CNSGH", "pusan": "KRPUS", "busan": "KRPUS", "vladivostok": "RUVVO"}

# Water-side map anchors for the control ports. The directory's coordinate
# locates the trade location and is often on shore or inland.
OVERRIDES = {
    "CNSGH": ("Shanghai", (121.950, 31.300), ("Шанхай", "Shanghai Port")),
    "KRPUS": ("Pusan", (129.109, 35.075), ("Busan", "Пусан", "Бусан", "Busan Port")),
    "RUVVO": ("Vladivostok", (131.845, 43.110), ("Владивосток", "Vladivostok Port")),
    "CNYTN": ("Yantian", None, ("Яньтянь",)),
    "SGSIN": ("Singapore", None, ("Сингапур",)),
    "HKHKG": ("Hong Kong", None, ("Hongkong", "Гонконг")),
    "NLRTM": ("Rotterdam", None, ("Роттердам",)),
    "RUVYP": ("Vostochny", None, ("Восточный",)),
    "RUNJK": ("Nakhodka", None, ("Находка",)),
    "JPTYO": ("Tokyo", None, ("Tokio", "Токио")),
    "JPTYK": ("Toyama", None, ()),
    "GBFXT": ("Felixstowe", None, ()),
}


def key(text: str) -> str:
    value = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in value if char.isalnum())


class Catalog:
    def __init__(self, path: Path | None = None):
        if path is None:
            path = DATA / "ports.csv"
            if not path.is_file():
                path = DATA / "demo_ports.csv"
        self.ports: dict[str, Port] = {}
        self.index: dict[str, set[str]] = defaultdict(set)
        with path.open(encoding="utf-8", newline="") as stream:
            for row in csv.DictReader(stream):
                code = row["code"]
                name, approach, aliases = OVERRIDES.get(code, (row["ascii"] or row["name"], None, ()))
                location = (float(row["lon"]), float(row["lat"])) if row["lon"] else None
                self.ports[code] = Port(code, name, location, approach)
                for alias in (name, row["name"], row["ascii"], *aliases):
                    if alias:
                        self.index[key(alias)].add(code)

    def resolve(self, text: str) -> Port:
        normalized = key(text)
        if normalized.upper() in self.ports:
            return self.ports[normalized.upper()]
        preferred = PREFERRED_NAMES.get(normalized)
        if preferred is not None and preferred in self.ports:
            return self.ports[preferred]
        matches = sorted(self.index.get(normalized, ()))
        if len(matches) == 1:
            return self.ports[matches[0]]
        if matches:
            raise RouteError(f"Название «{text}» неоднозначно. Укажите UN/LOCODE: {', '.join(matches[:12])}.")
        raise RouteError(f"Порт «{text}» не найден. Проверьте название или используйте UN/LOCODE.")

    def sequence(self, value: str) -> tuple[str, ...]:
        # An explicit separator preserves internal hyphens in names such as Port-of-Spain.
        if re.search(r"[,;→\n]|\s[-–—]\s", value):
            parts = re.split(r"[,;→\n]|\s+[-–—]\s+", value.strip())
        else:
            parts = re.split(r"[-–—]", value.strip())
        if len(parts) < 2 or any(not part.strip() for part in parts):
            raise RouteError("Укажите минимум два порта через запятую, стрелку или дефис.")
        if len(parts) > 24:
            raise RouteError("Лимит одного маршрута — 24 порта.")
        return tuple(self.resolve(part.strip()).code for part in parts)
