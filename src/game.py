import base64
import hashlib
import hmac
import json
import secrets
import time
import unicodedata
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from typing import Annotated, Literal

Name = Annotated[str, Field(min_length=1, max_length=80)]
Code = Annotated[str, Field(min_length=1, max_length=128)]
Pin = Annotated[str, Field(pattern=r"^[0-9]{6}$")]
SESSION_SECONDS = 3600
MAX_FAILURES = 8
WINDOW_SECONDS = 300


class Setup(BaseModel):
    request_id: UUID
    group: Name
    passcode: Code
    players: list[Name] = Field(min_length=2, max_length=49)


class Join(BaseModel):
    passcode: Code


class Reveal(BaseModel):
    action: Literal["protect", "open", "reopen"]
    pin: Pin | None = None


def clean_name(value):
    return unicodedata.normalize("NFC", " ".join(value.split()))


def alphabetical(value):
    folded = unicodedata.normalize("NFD", value.casefold())
    return "".join(c for c in folded if not unicodedata.combining(c)), value


def digest(key, *parts):
    message = json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()
    return hmac.new(key.encode(), message, hashlib.sha256).hexdigest()


def make_draw(names):
    cycle = names.copy()
    secrets.SystemRandom().shuffle(cycle)
    recipients = dict(zip(cycle, cycle[1:] + cycle[:1], strict=True))
    return [{"id": secrets.token_hex(8), "name": name, "recipient": recipients[name]}
            for name in sorted(names, key=alphabetical)]


def bearer(request):
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    return value if scheme.lower() == "bearer" else ""


def require_session(request, key, group_id):
    token = bearer(request)
    expiry, _, signature = token.partition(".")
    if (not expiry.isascii() or not expiry.isdigit() or len(expiry) > 12
            or int(expiry) <= time.time() or not signature.isascii()
            or not hmac.compare_digest(signature, digest(key, "session", group_id, expiry))):
        raise HTTPException(401, "Entre novamente com o código do grupo.")


async def check_credential(query, scope, correct, message):
    now = int(time.time())
    if correct:
        rows = await query(
            "SELECT failures, until_time FROM attempts WHERE scope = ?", scope)
    else:
        rows = await query("""
            INSERT INTO attempts(scope, failures, until_time) VALUES (?, 1, ?)
            ON CONFLICT(scope) DO UPDATE SET
                failures = CASE WHEN until_time <= ? THEN 1 ELSE min(failures + 1, ?) END,
                until_time = CASE WHEN until_time <= ? THEN excluded.until_time ELSE until_time END
            RETURNING failures, until_time
        """, scope, now + WINDOW_SECONDS, now, MAX_FAILURES, now)
    if rows and rows[0]["failures"] >= MAX_FAILURES and rows[0]["until_time"] > now:
        raise HTTPException(429, "Muitas tentativas. Aguarde cinco minutos e tente novamente.",
                            headers={"Retry-After": str(rows[0]["until_time"] - now)})
    if not correct:
        raise HTTPException(403, message)


async def group_draw(query, gid):
    rows = await query("SELECT draw FROM groups WHERE id = ?", gid)
    if not rows:
        raise HTTPException(404, "Grupo não encontrado.")
    return json.loads(rows[0]["draw"])


def application(resources):
    """resources(request) supplies a SQL query function, a private key and the admin password."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST"],
                       allow_headers=["Authorization", "Content-Type"])

    @app.middleware("http")
    async def private_responses(request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        return JSONResponse({"detail": "Confira os dados informados e tente novamente."},
                            status_code=422)

    @app.get("/api/groups")
    async def groups(request: Request):
        query, _, _ = resources(request)
        rows = await query("SELECT id, name FROM groups")
        return sorted(rows, key=lambda row: alphabetical(row["name"]))

    @app.post("/api/groups")
    async def create(request: Request, data: Setup):
        query, key, admin_password = resources(request)
        await check_credential(query, "admin", secrets.compare_digest(
            request.headers.get("authorization", "").encode(),
            b"Basic " + base64.b64encode(("admin:" + admin_password).encode())), "Senha de administrador incorreta.")
        name = clean_name(data.group)
        names = [clean_name(n) for n in data.players]
        if not name or any(not n for n in names) or not data.passcode.strip():
            raise HTTPException(422, "Preencha o grupo, o código e todos os nomes.")
        if len({n.casefold() for n in names}) != len(names):
            raise HTTPException(422, "Há nomes repetidos. Use um sobrenome ou apelido.")
        gid = str(data.request_id)
        fingerprint = digest(key, "setup", name, data.passcode, names)
        # Both unique keys are checked in the same insert as the immutable draw.
        rows = await query("""
            INSERT INTO groups(id, name, name_key, passcode_hash, setup_hash, draw)
            VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING RETURNING id, name
        """, gid, name, name.casefold(), digest(key, "group", gid, data.passcode),
            fingerprint, json.dumps(make_draw(names), ensure_ascii=False))
        if rows:
            return rows[0]
        existing = await query("SELECT id, name, setup_hash FROM groups WHERE id = ?", gid)
        if existing and hmac.compare_digest(existing[0]["setup_hash"], fingerprint):
            return {"id": gid, "name": existing[0]["name"]}
        raise HTTPException(409, "Já existe um sorteio com esse nome ou identificador.")

    @app.post("/api/groups/{gid}/join")
    async def join(gid: str, data: Join, request: Request):
        query, key, _ = resources(request)
        rows = await query("SELECT passcode_hash FROM groups WHERE id = ?", gid)
        if not rows:
            raise HTTPException(404, "Grupo não encontrado.")
        await check_credential(query, "group/" + gid, hmac.compare_digest(
            rows[0]["passcode_hash"], digest(key, "group", gid, data.passcode)),
            "Código do grupo incorreto.")
        expiry = str(int(time.time()) + SESSION_SECONDS)
        return {"token": expiry + "." + digest(key, "session", gid, expiry)}

    @app.get("/api/groups/{gid}/players")
    async def players(gid: str, request: Request):
        query, key, _ = resources(request)
        require_session(request, key, gid)
        members = await group_draw(query, gid)
        rows = await query("""
            SELECT player_id, pin_hash IS NOT NULL AS locked FROM openings WHERE group_id = ?
        """, gid)
        states = {r["player_id"]: "locked" if r["locked"] else "open" for r in rows}
        return [{"id": p["id"], "name": p["name"], "state": states.get(p["id"], "new")}
                for p in members]

    @app.post("/api/groups/{gid}/players/{pid}/reveal")
    async def reveal(gid: str, pid: str, data: Reveal, request: Request):
        query, key, _ = resources(request)
        require_session(request, key, gid)
        members = await group_draw(query, gid)
        member = next((m for m in members if m["id"] == pid), None)
        if member is None:
            raise HTTPException(404, "Participante não encontrado.")
        pin_hash = digest(key, "pin", gid, pid, data.pin) if data.pin is not None else None
        if data.action == "reopen":
            rows = await query("SELECT pin_hash FROM openings WHERE group_id = ? AND player_id = ?",
                               gid, pid)
            if not rows:
                raise HTTPException(409, "Confirme seu nome e escolha como abrir o sorteio.")
            saved = rows[0]["pin_hash"]
            if saved is not None:
                await check_credential(query, f"pin/{gid}/{pid}",
                                       hmac.compare_digest(saved, pin_hash or ""), "PIN incorreto.")
        else:
            if (data.action == "protect") != (pin_hash is not None):
                raise HTTPException(422, "Confira a opção de proteção e o PIN de seis dígitos.")
            rows = await query("""
                INSERT INTO openings(group_id, player_id, pin_hash) VALUES (?, ?, nullif(?, ''))
                ON CONFLICT DO NOTHING RETURNING player_id
            """, gid, pid, pin_hash or "")
            if not rows:
                raise HTTPException(409, "Este nome já foi aberto. Consulte a lista atualizada.")
        return {"recipient": member["recipient"]}

    return app
