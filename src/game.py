import base64
import hashlib
import hmac
import json
import re
import secrets
import time
import unicodedata
from datetime import date
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import AfterValidator, BaseModel, Field
from typing import Annotated, Literal

Name = Annotated[str, Field(min_length=1, max_length=80)]
Code = Annotated[str, Field(min_length=1, max_length=128)]
Pin = Annotated[str, Field(pattern=r"^[0-9]{6}$")]
SESSION_SECONDS = 3600
MAX_FAILURES = 8
WINDOW_SECONDS = 300


def calendar_date(value):
    return date.fromisoformat(value).isoformat()


EventDate = Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"), AfterValidator(calendar_date)]


class ChangeEventDate(BaseModel):
    event_date: EventDate | None


class Setup(BaseModel):
    event_date: EventDate | None = None
    request_id: UUID
    group: Name
    passcode: Code
    players: list[Name] = Field(min_length=2, max_length=49)


class Join(BaseModel):
    passcode: Code


class SetPin(BaseModel):
    pin: Pin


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


class Credentials(BaseModel):
    login: Name
    password: Code


class Invitation(Credentials):
    display_name: Name | None = None


class PasswordChange(BaseModel):
    current: Code
    password: Code


class Transfer(BaseModel):
    owner: str
    destination: str


class DeleteAccount(BaseModel):
    groups: list[str]


class DeleteGroup(BaseModel):
    name: Name


def check_new_login(login):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", login) or login in {
        "admin", "api", "administrador", "inicio", "grupos", "grupo", "index", "404"
    }:
        raise HTTPException(422, "Login inválido ou reservado. Use até 40 letras minúsculas, números ou hífens.")


def check_password(password):
    if not password.strip():
        raise HTTPException(422, "Informe uma senha.")


async def manager(request, resources, *, main_only=False):
    query, key, admin = resources(request)
    parts = bearer(request).split(".")
    denied = HTTPException(401, "Entre novamente no painel.")
    if len(parts) != 4:
        raise denied
    uid, revision, expiry, signature = parts
    if (not expiry.isascii() or not expiry.isdigit() or len(expiry) > 12
            or int(expiry) <= time.time() or not signature.isascii()
            or not hmac.compare_digest(signature, digest(key, "manager", uid, revision, expiry))):
        raise denied
    rows = await query("SELECT id,login,revision FROM organizers WHERE id=? AND revision=?", uid, revision)
    if not rows:
        raise denied
    if main_only and uid != "main":
        raise HTTPException(403, "Apenas o administrador principal pode fazer isso.")
    return rows[0]


def add_management(app, resources):
    @app.post("/api/panel/login")
    async def login(request: Request, data: Credentials):
        query, key, admin = resources(request)
        rows = await query("SELECT * FROM organizers WHERE login=?", data.login)
        user = rows[0] if rows else None
        correct = False
        if user:
            if user["id"] == "main":
                correct = secrets.compare_digest(admin.encode(), data.password.encode())
            else:
                correct = hmac.compare_digest(user["password_hash"], digest(key, "password", user["id"], data.password))
        scope = "admin" if data.login == "admin" else "organizer/" + (user["id"] if user else "unknown")
        await check_credential(query, scope, correct, "Login ou senha incorretos.")
        expiry = str(int(time.time()) + SESSION_SECONDS)
        parts = [user["id"], user["revision"], expiry]
        return {"token": ".".join([*parts, digest(key, "manager", *parts)]), "login": user["login"]}

    @app.get("/api/panel")
    async def dashboard(request: Request):
        user = await manager(request, resources)
        query, _, _ = resources(request)
        main = user["id"] == "main"
        groups = (await query("SELECT id,name,owner_id,event_date FROM groups ORDER BY name_key") if main else
                  await query("SELECT id,name,owner_id,event_date FROM groups WHERE owner_id=? ORDER BY name_key", user["id"]))
        accounts = await query("SELECT id,login FROM organizers ORDER BY login") if main else []
        return {"id": user["id"], "login": user["login"], "groups": groups, "accounts": accounts}

    @app.post("/api/panel/accounts")
    async def invite(request: Request, data: Invitation):
        await manager(request, resources, main_only=True)
        query, key, _ = resources(request)
        check_new_login(data.login)
        check_password(data.password)
        display_name = clean_name(data.display_name if data.display_name is not None else data.login)
        if not display_name:
            raise HTTPException(422, "Informe o nome do organizador.")
        uid = secrets.token_hex(16)
        rows = await query("""
            INSERT INTO organizers(id,login,password_hash,revision,display_name) VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING RETURNING id,login
        """, uid, data.login, digest(key, "password", uid, data.password), secrets.token_hex(12), display_name)
        if not rows:
            raise HTTPException(409, "Esse login já está em uso.")
        return rows[0]

    @app.post("/api/panel/password")
    async def change_password(request: Request, data: PasswordChange):
        user = await manager(request, resources)
        query, key, _ = resources(request)
        uid = user["id"]
        if uid == "main":
            raise HTTPException(403, "A senha principal é configurada na Cloudflare.")
        check_password(data.password)
        current = digest(key, "password", uid, data.current)
        matched = await query("SELECT id FROM organizers WHERE id=? AND password_hash=?", uid, current)
        await check_credential(query, "organizer/" + uid, bool(matched), "Senha atual incorreta.")
        rows = await query("""
            UPDATE organizers SET password_hash=?, revision=? WHERE id=? AND password_hash=? AND revision=?
            RETURNING id
        """, digest(key, "password", uid, data.password), secrets.token_hex(12), uid, current, user["revision"])
        if not rows:
            raise HTTPException(409, "A conta mudou. Entre novamente.")
        return {"ok": True}

    @app.post("/api/panel/accounts/{uid}/delete")
    async def delete_account(uid: str, request: Request, data: DeleteAccount):
        await manager(request, resources, main_only=True)
        if uid == "main":
            raise HTTPException(403, "A conta principal é protegida.")
        query, _, _ = resources(request)
        # Match the exact set the admin reviewed, including newly added or transferred groups.
        rows = await query("""
            DELETE FROM organizers WHERE id=? AND
              (SELECT count(*) FROM groups WHERE owner_id=?)=? AND NOT EXISTS
              (SELECT id FROM groups WHERE owner_id=? EXCEPT SELECT value FROM json_each(?))
            RETURNING id
        """, uid, uid, len(set(data.groups)), uid, json.dumps(data.groups))
        if not rows:
            raise HTTPException(409, "A conta ou seus grupos mudaram. Confira a lista atualizada.")
        return {"ok": True}

    @app.post("/api/panel/groups/{gid}/transfer")
    async def transfer_group(gid: str, request: Request, data: Transfer):
        await manager(request, resources, main_only=True)
        query, _, _ = resources(request)
        rows = await query("""
            UPDATE groups SET owner_id=? WHERE id=? AND owner_id=?
            AND EXISTS (SELECT 1 FROM organizers WHERE id=?)
            AND NOT EXISTS (SELECT 1 FROM groups other WHERE other.owner_id=?
                            AND other.name_key=groups.name_key AND other.id<>groups.id)
            RETURNING id
        """, data.destination, gid, data.owner, data.destination, data.destination)
        if not rows:
            raise HTTPException(409, "Transferência indisponível. Verifique o proprietário e se já existe um grupo com esse nome no destino.")
        return {"ok": True}

    @app.post("/api/panel/groups/{gid}/date")
    async def change_event_date(gid: str, request: Request, data: ChangeEventDate):
        user = await manager(request, resources)
        query, _, _ = resources(request)
        rows = await query("""
            UPDATE groups SET event_date=nullif(?, '') WHERE id=? AND owner_id=?
            AND EXISTS (SELECT 1 FROM organizers WHERE id=groups.owner_id AND revision=?)
            RETURNING id
        """, data.event_date or "", gid, user["id"], user["revision"])
        if not rows:
            raise HTTPException(403, "Apenas o proprietário atual pode editar a data deste grupo.")
        return {"ok": True}

    @app.post("/api/panel/groups/{gid}/delete")
    async def delete_group(gid: str, request: Request, data: DeleteGroup):
        user = await manager(request, resources)
        query, _, _ = resources(request)
        rows = await query("""
            DELETE FROM groups WHERE id=? AND name=? AND owner_id=?
            AND EXISTS (SELECT 1 FROM organizers WHERE id=groups.owner_id AND revision=?)
            RETURNING id
        """, gid, data.name, user["id"], user["revision"])
        if not rows:
            raise HTTPException(409, "Confira o nome do grupo e se ele ainda pertence à sua conta.")
        return {"ok": True}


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

    add_management(app, resources)

    async def public_page(request, owner):
        query, _, _ = resources(request)
        rows = await query("""
            SELECT coalesce(o.display_name, o.login) AS display_name, g.id, g.name, g.event_date
            FROM organizers o LEFT JOIN groups g ON g.owner_id=o.id
            WHERE o.login=? AND (o.id<>'main' OR ?=1)
        """, owner if owner is not None else "admin", int(owner is None))
        if not rows:
            raise HTTPException(404, "Organizador não encontrado.")
        groups = []
        for row in rows:
            if row["id"] is not None:
                group = {"id": row["id"], "name": row["name"]}
                if row["event_date"]:
                    group["event_date"] = row["event_date"]
                groups.append(group)
        groups.sort(key=lambda group: alphabetical(group["name"]))
        return {"display_name": rows[0]["display_name"], "groups": groups}

    @app.get("/api/pages/{owner}")
    async def organizer_page(owner: str, request: Request):
        return await public_page(request, owner)

    @app.get("/api/groups")
    async def groups(request: Request, owner: str | None = None):
        return (await public_page(request, owner))["groups"]

    @app.post("/api/groups")
    async def create(request: Request, data: Setup):
        query, key, admin_password = resources(request)
        if bearer(request):
            user = await manager(request, resources)
        else:
            # Preserve the existing admin client during deployment.
            await check_credential(query, "admin", secrets.compare_digest(
                request.headers.get("authorization", "").encode(),
                b"Basic " + base64.b64encode(("admin:" + admin_password).encode())), "Senha de administrador incorreta.")
            user = {"id": "main", "revision": "1"}
        name = clean_name(data.group)
        names = [clean_name(n) for n in data.players]
        if not name or any(not n for n in names) or not data.passcode.strip():
            raise HTTPException(422, "Preencha o grupo, o código e todos os nomes.")
        if len({n.casefold() for n in names}) != len(names):
            raise HTTPException(422, "Há nomes repetidos. Use um sobrenome ou apelido.")
        gid = str(data.request_id)
        fingerprint = digest(key, "setup", name, data.passcode, names)
        if data.event_date is not None:
            fingerprint = digest(key, "dated-setup", fingerprint, data.event_date)
        # Both unique keys are checked in the same insert as the immutable draw.
        rows = await query("""
            INSERT INTO groups(id, name, name_key, passcode_hash, setup_hash, draw, event_date, owner_id)
            SELECT ?, ?, ?, ?, ?, ?, nullif(?, ''), id FROM organizers WHERE id=? AND revision=? ON CONFLICT DO NOTHING RETURNING id, name
        """, gid, name, name.casefold(), digest(key, "group", gid, data.passcode),
            fingerprint, json.dumps(make_draw(names), ensure_ascii=False), data.event_date or "", user["id"], user["revision"])
        if rows:
            return rows[0]
        existing = await query("SELECT id, name, setup_hash FROM groups WHERE id = ? AND owner_id = ?", gid, user["id"])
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

    @app.post("/api/groups/{gid}/players/{pid}/pin")
    async def protect_open_envelope(gid: str, pid: str, data: SetPin, request: Request):
        query, key, _ = resources(request)
        require_session(request, key, gid)
        rows = await query("""
            UPDATE openings SET pin_hash = ?
            WHERE group_id = ? AND player_id = ? AND pin_hash IS NULL
            RETURNING player_id
        """, digest(key, "pin", gid, pid, data.pin), gid, pid)
        if not rows:
            raise HTTPException(409, "Este envelope já não está aberto sem PIN. Consulte a lista atualizada.")
        return {"state": "locked"}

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
