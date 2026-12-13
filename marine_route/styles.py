from dataclasses import dataclass

from .model import COLORS, DEFAULT_RETURN, DIRECTIONS


@dataclass(frozen=True)
class MapStyle:
    name: str
    water: str
    land: str
    coast: str
    port: str
    lines: tuple[str, str, str, str]
    text: str = "#17262d"
    panel: str = "#ffffff"
    guide: str = "#456675"
    marker_size: int = 36

    def route_colors(self, spec):
        if self is HUB_STYLE:
            return spec.color, spec.return_color
        return (self.lines[0] if spec.color == COLORS[0] else spec.color,
                self.lines[1] if spec.return_color == DEFAULT_RETURN else spec.return_color)

    def direction_color(self, name, spec):
        if self is HUB_STYLE:
            return DIRECTIONS.get(name, spec.return_color)
        return self.lines[DIRECTION_INDEX[name]] if name else self.guide

    def swatches(self):
        primary, secondary = (COLORS[0], DEFAULT_RETURN) if self is HUB_STYLE else self.lines[:2]
        return self.water, self.land, primary, secondary


DIRECTION_INDEX = {key: i for i, key in enumerate(DIRECTIONS)}
HUB_STYLE = MapStyle("HUB Shipping", "#bdd9de", "#ffffff", "#76c7d7", "#142e57", tuple(DIRECTIONS.values()))

# Independent chart palettes inspired by the carriers' public visual materials.
MAP_STYLES = {
    "hub": HUB_STYLE,
    "fesco": MapStyle("FESCO", "#e4f2fb", "#f7f9fc", "#8fb6d3", "#152b59",
                      ("#183870", "#0275a0", "#b93445", "#986124"), marker_size=42),
    "msc": MapStyle("MSC", "#20252b", "#393e45", "#666e77", "#f5cc4d",
                    ("#ffce42", "#eeeae0", "#64bfd0", "#ea8c72"), text="#f5f2e9",
                    panel="#2b3036", guide="#a2afb8", marker_size=41),
    "maersk": MapStyle("Maersk", "#edf7fc", "#fdfefe", "#a9c7d5", "#006e9d",
                       ("#007eab", "#203e5d", "#9d572a", "#497555"), guide="#496d7c"),
    "cma-cgm": MapStyle("CMA CGM", "#deedf7", "#ffffff", "#a4b9d1", "#182a52",
                        ("#b62d3e", "#173464", "#086c77", "#80549b"), guide="#58677e"),
    "cosco": MapStyle("COSCO Shipping", "#e7edf9", "#f8fafd", "#9baed4", "#1a4392",
                      ("#2051a8", "#a73048", "#186f73", "#77529d"), guide="#566c91"),
    "hapag-lloyd": MapStyle("Hapag-Lloyd", "#ebf2f5", "#fffaf2", "#acb9bf", "#1e3760",
                            ("#bc4a16", "#243d63", "#147570", "#80548e"), guide="#626b75", marker_size=40),
    "one": MapStyle("ONE", "#f4eaf3", "#fefcfd", "#c5a6bf", "#8f1457",
                    ("#ab0b68", "#4d266c", "#116e74", "#855325"), guide="#785c73"),
    "evergreen": MapStyle("Evergreen", "#e9f4f0", "#f8fbf2", "#95baaa", "#156040",
                          ("#156f48", "#8c600f", "#23588a", "#9e3b58"), guide="#4c7161"),
    "hmm": MapStyle("HMM", "#edf1f8", "#ffffff", "#a8b7cc", "#1c3158",
                    ("#af2749", "#253962", "#146d72", "#805c25"), guide="#59697e"),
    "yang-ming": MapStyle("Yang Ming", "#e7f2ef", "#fdf8ed", "#9dbab4", "#a73038",
                          ("#b82f3d", "#245786", "#226b55", "#7d4d86"), guide="#586e6a"),
    "zim": MapStyle("ZIM", "#182942", "#324867", "#68829f", "#58dbda",
                    ("#5ee4dd", "#81bfff", "#f4bd6d", "#ee8fb7"), text="#eef5ff",
                    panel="#25364f", guide="#a7b9d0", marker_size=42),
}
