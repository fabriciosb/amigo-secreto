from contextlib import closing
import os
import sqlite3
from pathlib import Path

from fastapi.staticfiles import StaticFiles

from .game import application

ROOT = Path(__file__).resolve().parents[1]


def local_app(db_path, key, admin_password):
    if not key or not admin_password:
        raise RuntimeError("Configure APP_KEY e ADMIN_PASSWORD.")
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as db:
        db.executescript((ROOT / "migrations/0001_draws.sql").read_text())

    async def query(sql, *params):
        db = sqlite3.connect(db_path, timeout=10)
        try:
            db.row_factory = sqlite3.Row
            with db:
                return [dict(row) for row in db.execute(sql, params)]
        finally:
            db.close()

    app = application(lambda request: (query, key, admin_password))
    app.mount("/", StaticFiles(directory=ROOT / "public", html=True), name="site")
    return app


def from_environment():
    return local_app(os.getenv("AMIGO_DB", ROOT / ".local/game.sqlite3"),
                     os.environ["APP_KEY"], os.environ["ADMIN_PASSWORD"])
