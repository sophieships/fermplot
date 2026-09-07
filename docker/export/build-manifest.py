"""Record what this export image renders with, so every output file can name it.

Runs once at image build. The coordinator hashes the resulting file into the
``renderer_build`` every attempt, worker registration and stored file carries, so two
images with a different renderer bundle, browser, fonts or Node produce different builds.
"""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

RENDER_ROOT = Path("/opt/fermplot-export")
FONT_ROOT = Path("/usr/share/fonts/truetype/dejavu")
PROFILE = "publication-v1"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _fonts_digest() -> str:
    digest = hashlib.sha256()
    for font in sorted(FONT_ROOT.glob("*.ttf")):
        digest.update(font.name.encode())
        digest.update(font.read_bytes())
    return digest.hexdigest()


def _version(*command: str) -> str:
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout.strip()


def main(target: str) -> int:
    """Write the build manifest to ``target``."""
    manifest = {
        "profile": PROFILE,
        "profile_sha256": _sha256(RENDER_ROOT / "profile.json"),
        "echarts_sha256": (RENDER_ROOT / "echarts-sha256").read_text().strip(),
        "renderer_sha256": _sha256(RENDER_ROOT / "render.js"),
        "echarts": (RENDER_ROOT / "echarts-version").read_text().strip(),
        "browser": _version("/usr/bin/chromium", "--version"),
        "browser_package": _version("dpkg-query", "-W", "-f=${Version}", "chromium"),
        "browser_sha256": _sha256(Path("/usr/lib/chromium/chromium")),
        "node_sha256": _sha256(Path("/usr/local/bin/node")),
        "node": _version("/usr/local/bin/node", "--version"),
        "fonts_sha256": _fonts_digest(),
        "fonts_package": _version("dpkg-query", "-W", "-f=${Version}", "fonts-dejavu-core"),
    }
    Path(target).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
