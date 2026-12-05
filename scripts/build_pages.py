"""Build the GitHub Pages artifact from public/ into the supplied directory."""
import json
import os
import shutil
import sys
from pathlib import Path
from urllib.parse import urlsplit


def build(destination, origin, base_path):
    origin = origin.rstrip("/")
    url = urlsplit(origin)
    if url.scheme != "https" or not url.hostname or url.path or url.query or url.fragment or url.username:
        raise ValueError("Configure API_ORIGIN com a origem HTTPS do Worker.")
    root = "/" + base_path.strip("/") + "/" if base_path.strip("/") else "/"
    shutil.copytree(Path(__file__).resolve().parents[1] / "public", destination)
    index = destination / "index.html"
    page = index.read_text().replace('data-root="/"', f'data-root="{root}"')
    for asset in ("style.css", "config.js", "app.js", "panel.js"):
        page = page.replace(f'"/{asset}"', f'"{root}{asset}"')
    index.write_text(page)
    (destination / "404.html").write_text(page)
    (destination / "config.js").write_text("window.AMIGO_API = " + json.dumps(origin) + ";\n")


if __name__ == "__main__":
    build(Path(sys.argv[1]), os.environ["API_ORIGIN"], os.environ["BASE_PATH"])
