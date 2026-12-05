from contextlib import closing
import os
import sqlite3
from pathlib import Path

from fastapi.responses import FileResponse
from starlette.exceptions import HTTPException as StaticError
from fastapi.staticfiles import StaticFiles

from .game import application

ROOT = Path(__file__).resolve().parents[1]


class OrganizerPages(StaticFiles):
    async def get_response(self, path, scope):
        try:
            return await super().get_response(path, scope)
        except StaticError as exc:
            if exc.status_code != 404 or "/" in path.strip("/") or "." in path:
                raise
            return FileResponse(ROOT / "public/index.html", status_code=404)


def local_app(db_path, key, admin_password):
    if not key or not admin_password:
        raise RuntimeError("Configure APP_KEY e ADMIN_PASSWORD.")
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as db:
        db.execute("PRAGMA foreign_keys = ON")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        for path in sorted((ROOT / "migrations").glob("*.sql")):
            number = int(path.name.split("_")[0])
            if number > version:
                db.executescript(f"BEGIN IMMEDIATE;\n{path.read_text()}\nPRAGMA user_version={number}; COMMIT;")

    async def query(sql, *params):
        db = sqlite3.connect(db_path, timeout=10)
        try:
            db.execute("PRAGMA foreign_keys = ON")
            db.row_factory = sqlite3.Row
            with db:
                return [dict(row) for row in db.execute(sql, params)]
        finally:
            db.close()

    app = application(lambda request: (query, key, admin_password))
    app.mount("/", OrganizerPages(directory=ROOT / "public", html=True), name="site")
    return app


def from_environment():
    return local_app(os.getenv("AMIGO_DB", ROOT / ".local/game.sqlite3"),
                     os.environ["APP_KEY"], os.environ["ADMIN_PASSWORD"])
