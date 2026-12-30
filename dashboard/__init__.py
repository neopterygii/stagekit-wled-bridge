"""Assemble the self-contained status page once, at server startup."""

import json
from pathlib import Path

VIEWS = (
    "status.html", "timing.html",
    "controls.html", "patterns.html", "health.html",
)
# Classic scripts share a single scope. Keep declarations before startup.
SCRIPTS = (
    "state.js", "preview.js", "controls.js", "idle.js", "settings.js",
    "output.js", "patterns.js", "remote.js", "health.js", "timing.js", "pod.js", "stage.js", "stream.js",
)
FILES = ("page.html", "dashboard.css", *VIEWS, *SCRIPTS)


def _assemble() -> str:
    directory = Path(__file__).resolve().parent
    parts = {name: (directory / name).read_text(encoding="utf-8").rstrip("\n") for name in FILES}
    from settings import PALETTES

    colors = {k: v["colors"] for k, v in PALETTES.items()}
    encoded = json.dumps(colors, allow_nan=False).replace("<", r"\u003c")
    assert parts["settings.js"].count("/*PALETTE_COLORS*/{}") == 1
    parts["settings.js"] = parts["settings.js"].replace("/*PALETTE_COLORS*/{}", encoded)
    return parts["page.html"].format(
        css=parts["dashboard.css"],
        views="\n\n".join(parts[name] for name in VIEWS),
        scripts="\n\n".join(parts[name] for name in SCRIPTS),
    ) + "\n"


STATUS_HTML = _assemble()
