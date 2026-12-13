import csv
from collections import defaultdict
from pathlib import Path
import re
import unicodedata

from .model import Port, RouteError

DATA = Path(__file__).resolve().parents[1] / "data"
PREFERRED_NAMES = {
    "shanghai": "CNSGH",
    "cnsha": "CNSGH",
    "pusan": "KRPUS",
    "busan": "KRPUS",
    "vladivostok": "RUVVO",
    "tianjin": "CNTXG",
    "tianjinport": "CNTXG",
    "xingang": "CNTXG",
    "hochiminh": "VNSGN",
    "portklang": "MYPKG",
}

# Water-side map anchors for the control ports. The directory's coordinate
# locates the trade location and is often on shore or inland.
OVERRIDES = {
    "CNSGH": ("Shanghai", (121.950, 31.300), ("Шанхай", "Shanghai Port")),
    "KRPUS": ("Pusan", (129.109, 35.075), ("Busan", "Пусан", "Бусан", "Busan Port")),
    "RUVVO": ("Vladivostok", (131.845, 43.110), ("Владивосток", "Vladivostok Port")),
    "RULED": ("St. Petersburg", None, ("Saint Petersburg", "St Petersburg", "Санкт-Петербург", "Питер")),
    "CNTXG": ("Tianjin (Xingang)", (117.676003, 38.913717),
              ("Xingang", "Tianjin", "Tianjin Port", "Xingang Port", "Tianjin Xin Gang",
               "Xingang (Tianjin)", "Tientsin", "Тяньцзинь", "Синьган", "天津", "天津新港")),
    "CNYTN": ("Yantian", None, ("Яньтянь",)),
    "SGSIN": ("Singapore", None, ("Сингапур",)),
    "HKHKG": ("Hong Kong", None, ("Hongkong", "Гонконг")),
    "NLRTM": ("Rotterdam", None, ("Роттердам",)),
    "RUVYP": ("Vostochny", None, ("Восточный", "Vostichny")),
    "CNSTG": ("Shantou", None, ("Swatow", "Шаньтоу")),
    "RUNJK": ("Nakhodka", None, ("Находка",)),
    "JPTYO": ("Tokyo", None, ("Tokio", "Токио")),
    "JPTYK": ("Toyama", None, ()),
    "GBFXT": ("Felixstowe", None, ()),
    "BRITJ": ("Itajaí", (-48.613, -26.907), ("Itajai",)),
    "BRPNG": ("Paranaguá", (-48.516667, -25.5), ("Paranagua",)),
    "BRSSZ": ("Santos", (-46.316667, -23.933333), ()),
    "CNTAC": ("Taicang", (121.24, 31.638), ("Taicang Port",)),
    "IDBLW": ("Belawan", (98.7667, 3.9167), ("Belawan, Sumatra",)),
    "IDSRG": ("Semarang", (110.42, -6.914), ("Tanjung Emas",)),
    "INCOK": ("Kochi", (76.229, 9.967), ("Cochin",)),
    "INIXY": ("Kandla", (70.115, 22.847), ("Deendayal Port",)),
    "INNSA": ("Nhava Sheva", (72.895, 18.925), ("JNPA",)),
    "INTUT": ("Tuticorin", (78.235, 8.755), ("Thoothukudi",)),
    "MYPKG": ("Port Klang", (101.332, 2.972), ("Pelabuhan Klang",)),
    "RUKGD": ("Kaliningrad", (19.835, 54.658), ()),
    "TRADY": ("Sanko (Yumurtalık)", (35.815, 36.77), ("Sanko", "Sanko Port", "Yumurtalik", "TBH Port Adana")),
    "TRDRC": ("Safiport (Derince)", (29.815, 40.748), ("Safiport", "Safiport Derince")),
    "TRMAD": ("Istanbul (Mardaş)", (28.686, 40.955), ("Istanbul (Mardas)", "Mardas")),
    "VNSGN": ("Ho Chi Minh City", (107.05, 10.333), ("Ho Chi Minh", "Saigon")),
}

# Terminal qualifiers use the parent port's checked water approach.
TERMINALS = {
    "RUVVO": (
        ("VMTP", "VMTP", ("ВМТП", "торговый", "торговый порт", "Commercial Port")),
        ("SOLLERS", "Sollers", ("Соллерс", "Пасифик Лоджистик", "Pacific Logistics")),
        ("FISH", "Fish Port", ("Рыбный", "рыбный порт", "Владморрыбпорт", "ВМРП")),
    ),
    "RULED": (("FCT", "FCT", ("ПКТ", "Первый контейнерный терминал", "First Container Terminal")),),
}


def key(text: str) -> str:
    value = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in value if char.isalnum())


def short_port_name(name: str) -> str:
    name = re.split(r"[,()]", name, maxsplit=1)[0].strip()
    name = re.sub(r"^(?:port of|порт)\s+", "", name, flags=re.IGNORECASE)
    return re.sub(r"\s+(?:port|pt|harbou?r)$", "", name, flags=re.IGNORECASE)


class Catalog:
    def __init__(self, path: Path | None = None):
        if path is None:
            path = DATA / "ports.csv"
            if not path.is_file():
                path = DATA / "demo_ports.csv"
        self.ports: dict[str, Port] = {}
        self.index: dict[str, set[str]] = defaultdict(set)
        self.short_index: dict[str, set[str]] = defaultdict(set)
        with path.open(encoding="utf-8", newline="") as stream:
            for row in csv.DictReader(stream):
                code = row["code"]
                name, approach, aliases = OVERRIDES.get(code, (row["ascii"] or row["name"], None, ()))
                location = (float(row["lon"]), float(row["lat"])) if row["lon"] else None
                self.ports[code] = Port(code, name, location, approach)
                for alias in (name, row["name"], row["ascii"], *aliases):
                    if alias:
                        self.index[key(alias)].add(code)
                        short = key(short_port_name(alias))
                        if short and short != key(alias):
                            self.short_index[short].add(code)
        for parent_code, terminals in TERMINALS.items():
            parent = self.ports.get(parent_code)
            if parent is None:
                continue
            parent_names = (parent_code, parent.name, *OVERRIDES[parent_code][2])
            for suffix, name, aliases in terminals:
                code = f"{parent_code}:{suffix}"
                label = f"{parent.name} ({name})"
                self.ports[code] = Port(code, label, parent.location, parent.approach, parent_code)
                for alias in (code, name, *aliases):
                    self.index[key(alias)].add(code)
                    for parent_name in parent_names:
                        self.index[key(f"{parent_name} {alias}")].add(code)

    def _codes_for_key(self, normalized: str) -> set[str]:
        if normalized.upper() in self.ports:
            return {normalized.upper()}
        preferred = PREFERRED_NAMES.get(normalized)
        if preferred is not None and preferred in self.ports:
            return {preferred}
        return self.index.get(normalized) or self.short_index.get(normalized, set())

    def _match(self, text: str) -> set[str]:
        return self._codes_for_key(key(text)) or self._codes_for_key(key(short_port_name(text)))

    def resolve(self, text: str) -> Port:
        codes = self._codes_for_key(key(text))
        qualifier = re.fullmatch(r"\s*(.+?)\s*\(([^()]*)\)\s*", text)
        if not codes and qualifier:
            parents = self._match(qualifier[1]) & TERMINALS.keys()
            if parents:
                supported = ", ".join(terminal[1] for parent in sorted(parents) for terminal in TERMINALS[parent])
                raise RouteError(f"Терминал «{qualifier[2]}» для «{qualifier[1]}» не найден. Доступны {supported}.")
        codes = codes or self._match(text)
        if not codes and "/" in text:
            parts = [part.strip() for part in text.split("/")]
            if any(not part for part in parts):
                raise RouteError("По обе стороны «/» укажите название одного и того же порта.")
            aliases = [self._match(part) for part in parts]
            if all(aliases):
                codes = set.intersection(*aliases)
                if not codes:
                    raise RouteError("Через «/» указываются названия одного порта. "
                                     "Для отдельных остановок используйте «→».")
            else:
                missing = next(part for part, found in zip(parts, aliases) if not found)
                raise RouteError(f"Порт «{missing}» не найден. Проверьте название или используйте UN/LOCODE.")
        matches = sorted(codes)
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
            # Preserve hyphens inside a terminal qualifier in parentheses.
            parts = re.split(r"[-–—](?![^()]*\))", value.strip())
        if len(parts) < 2 or any(not part.strip() for part in parts):
            raise RouteError("Укажите минимум два порта через запятую, стрелку или дефис.")
        if len(parts) > 24:
            raise RouteError("Лимит одного маршрута — 24 порта.")
        return tuple(self.resolve(part.strip()).code for part in parts)
