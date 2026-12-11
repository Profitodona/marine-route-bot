"""Install the three Natural Earth archives used by the map renderer."""

import hashlib
from pathlib import Path
import urllib.request


ROOT = Path(__file__).resolve().parents[1] / "data"
BASE = "https://naturalearth.s3.amazonaws.com/"
ARCHIVES = {
    "land.zip": ("10m_physical/ne_10m_land.zip",
                 "e547d749445eaa0964aba76738090ec88f5e63c4585122170f98c67a7ea922dc"),
    "minor.zip": ("10m_physical/ne_10m_minor_islands.zip",
                  "47c0b3ce26df7b4dbabdbb251023918cb2f5c83462a426288f1f253da7284db2"),
    "boundaries.zip": ("10m_cultural/ne_10m_admin_0_boundary_lines_land.zip",
                       "16ead035f539c8b6c23650c5845d86ad3556553e7456bdf9b4730210f26aacbe"),
}


def install():
    ROOT.mkdir(exist_ok=True)
    for name, (source, expected) in ARCHIVES.items():
        target = ROOT / name
        if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == expected:
            continue
        with urllib.request.urlopen(BASE + source, timeout=60) as response:
            contents = response.read()
        if hashlib.sha256(contents).hexdigest() != expected:
            raise RuntimeError(f"The Natural Earth archive changed: {name}")
        temporary = target.with_suffix(".download")
        temporary.write_bytes(contents)
        temporary.replace(target)
        print(f"Installed {target.name}")


if __name__ == "__main__":
    install()
