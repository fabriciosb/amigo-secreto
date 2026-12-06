import asyncio
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from uuid import uuid4

import httpx

from src.game import digest, make_draw
from src.local import ROOT, local_app


class OrganizerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db_path = Path(tmp.name) / "test.db"
        self.password, key = uuid4().hex, uuid4().hex
        self.legacy = make_draw(["Maria", "José"])
        with closing(sqlite3.connect(db_path)) as db:
            db.executescript((ROOT / "migrations/0001_draws.sql").read_text())
            db.execute("INSERT INTO groups VALUES (?,?,?,?,?,?)", (
                "legacy", "Antigo", "antigo", digest(key, "group", "legacy", "abc"), "hash", json.dumps(self.legacy)))
            pid = self.legacy[0]["id"]
            db.execute("INSERT INTO openings VALUES (?,?,?)", (
                "legacy", pid, digest(key, "pin", "legacy", pid, "000123")))
            db.commit()
        app = local_app(db_path, key, self.password)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)
        self.admin = await self.login("admin", self.password)

    async def login(self, login, password):
        r = await self.client.post("/api/panel/login", json={"login": login, "password": password})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": "Bearer " + r.json()["token"]}

    async def post(self, path, auth, data, status=200):
        r = await self.client.post("/api/" + path, headers=auth, json=data)
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    async def invite(self, login):
        account = await self.post("panel/accounts", self.admin, {"login": login, "password": "inicial"})
        return account["id"], await self.login(login, "inicial")

    async def group(self, owner, name):
        return (await self.post("groups", owner, {
            "request_id": str(uuid4()), "group": name, "passcode": "abc", "players": ["Ana", "Bia", "Caio"]
        }))["id"]

    async def test_legacy(self):
        self.assertEqual((await self.client.get("/api/groups")).json(), [{"id": "legacy", "name": "Antigo"}])
        token = (await self.post("groups/legacy/join", {}, {"passcode": "abc"}))["token"]
        auth = {"Authorization": "Bearer " + token}
        player = self.legacy[0]
        reveal = await self.post(f"groups/legacy/players/{player['id']}/reveal", auth,
                                 {"action": "reopen", "pin": "000123"})
        self.assertEqual(reveal["recipient"], player["recipient"])
        self.assertEqual((await self.client.get("/api/panel", headers=auth)).status_code, 401)

    async def test_ownership(self):
        a, ana = await self.invite("ana")
        b, bia = await self.invite("bia")
        first = await self.group(ana, "Natal")
        second = await self.group(bia, "Natal")
        transfer = f"panel/groups/{first}/transfer"
        delete = f"panel/groups/{first}/delete"
        target = {"owner": a, "destination": b}
        await self.post(transfer, bia, target, 403)
        await self.post(transfer, self.admin, target, 409)
        await self.post(delete, self.admin, {"name": "Natal"}, 409)
        await self.post(delete, bia, {"name": "Natal"}, 409)
        await self.post(f"panel/groups/{second}/delete", bia, {"name": "Natal"})
        await self.post(transfer, self.admin, target)
        await self.post(delete, ana, {"name": "Natal"}, 409)
        self.assertEqual((await self.client.get("/api/groups?owner=ana")).json(), [])
        self.assertEqual((await self.client.get("/api/groups?owner=bia")).json()[0]["id"], first)
        remaining = await self.group(ana, "Outros")
        await self.post(f"panel/accounts/{a}/delete", self.admin, {"groups": []}, 409)
        await self.post(f"panel/accounts/{a}/delete", self.admin, {"groups": [remaining]})
        self.assertEqual((await self.client.get("/api/panel", headers=ana)).status_code, 401)
        self.assertEqual((await self.client.get("/api/groups?owner=ana")).status_code, 404)
        await self.post(f"groups/{remaining}/join", {}, {"passcode": "abc"}, 404)
        await self.post(f"groups/{first}/join", {}, {"passcode": "abc"})

    async def test_password_and_permissions(self):
        uid, auth = await self.invite("convidado")
        await self.post("panel/accounts", auth, {"login": "novo", "password": "senha"}, 403)
        await self.post(f"panel/accounts/{uid}/delete", auth, {"groups": []}, 403)
        await self.post("panel/accounts/main/delete", self.admin, {"groups": []}, 403)
        for name in ["api", "admin", "com espaço", "A", "-inicio"]:
            await self.post("panel/accounts", self.admin, {"login": name, "password": "senha"}, 422)
        await self.post("panel/accounts", self.admin, {"login": "convidado", "password": "senha"}, 409)
        await self.post("panel/password", auth, {"current": "errada", "password": "nova"}, 403)
        await self.post("panel/password", auth, {"current": "inicial", "password": "nova"})
        self.assertEqual((await self.client.get("/api/panel", headers=auth)).status_code, 401)
        await self.post("panel/login", {}, {"login": "convidado", "password": "inicial"}, 403)
        await self.login("convidado", "nova")

    async def test_public_display_name_and_owner_event_date(self):
        account = await self.post("panel/accounts", self.admin, {
            "login": "maria", "display_name": "  Maria  Júlia ", "password": "senha"
        })
        auth = await self.login("maria", "senha")

        async def page():
            response = await self.client.get("/api/pages/maria")
            self.assertEqual(response.status_code, 200)
            return response.json()

        self.assertEqual(await page(), {"display_name": "Maria Júlia", "groups": []})
        setup = {"request_id": str(uuid4()), "group": "Festa", "passcode": "abc",
                 "players": ["Maria", "José"], "event_date": "2028-02-29"}
        gid = (await self.post("groups", auth, setup))["id"]
        path = f"panel/groups/{gid}/date"
        self.assertEqual((await page())["groups"][0]["event_date"], "2028-02-29")
        await self.post(path, self.admin, {"event_date": None}, 403)
        await self.post(path, auth, {"event_date": "2027-02-29"}, 422)
        await self.post(path, auth, {"event_date": "31/12/2027"}, 422)
        await self.post(path, auth, {"event_date": "2027-12-31"})
        await self.post("groups", auth, setup)
        self.assertEqual((await page())["groups"][0]["event_date"], "2027-12-31")
        await self.post(f"panel/groups/{gid}/transfer", self.admin, {
            "owner": account["id"], "destination": "main"})
        await self.post(path, auth, {"event_date": None}, 403)
        public = (await self.client.get("/api/groups")).json()
        self.assertEqual(next(g for g in public if g["id"] == gid)["event_date"], "2027-12-31")
        await self.post(path, self.admin, {"event_date": None})
        public = (await self.client.get("/api/groups")).json()
        self.assertNotIn("event_date", next(g for g in public if g["id"] == gid))
        await self.post("panel/accounts", self.admin, {
            "login": "outra", "display_name": "   ", "password": "senha"}, 422)
        await self.invite("antiga")
        self.assertEqual((await self.client.get("/api/pages/antiga")).json()["display_name"], "antiga")

    async def test_competing_transfer_and_delete(self):
        uid, auth = await self.invite("dona")
        gid = await self.group(auth, "Grupo")
        base = "/api/panel/groups/" + gid
        responses = await asyncio.gather(
            self.client.post(base + "/transfer", headers=self.admin, json={"owner": uid, "destination": "main"}),
            self.client.post(base + "/delete", headers=auth, json={"name": "Grupo"}))
        self.assertEqual(sorted(r.status_code for r in responses), [200, 409])
        root = (await self.client.get("/api/groups")).json()
        self.assertEqual(any(g["id"] == gid for g in root), responses[0].status_code == 200)
