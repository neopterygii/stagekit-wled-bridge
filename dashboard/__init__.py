"""Assemble the self-contained status page once, at server startup."""

from pathlib import Path

VIEWS = (
    "health.html", "status.html", "preview.html", "pod.html", "log.html",
    "controls.html", "patterns.html",
)
# Classic scripts share a single scope. Keep declarations before startup.
SCRIPTS = (
    "zones.js", "pod.js", "log.js", "controls.js", "idle.js", "settings.js",
    "output.js", "patterns.js", "preview.js", "health.js", "state.js", "stream.js",
)
FILES = ("page.html", "dashboard.css", *VIEWS, *SCRIPTS)


def _assemble() -> str:
    directory = Path(__file__).resolve().parent
    parts = {name: (directory / name).read_text(encoding="utf-8").rstrip("\n") for name in FILES}
    return parts["page.html"].format(
        css=parts["dashboard.css"],
        views="\n\n".join(parts[name] for name in VIEWS),
        scripts="\n\n".join(parts[name] for name in SCRIPTS),
    ) + "\n"


STATUS_HTML = _assemble()
