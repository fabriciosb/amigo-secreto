import asyncio
import base64
import secrets
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

import httpx

from src.local import local_app


class GameTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.password = secrets.token_hex(16)
        self.app = local_app(Path(temp.name) / "test.db", secrets.token_hex(32), self.password)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),
                                        base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)

    async def create(self, n=3):
        data = {"request_id": str(uuid4()), "group": str(uuid4()), "passcode": "grupo",
                "players": [f"Pessoa {i}" for i in range(n)]}
        header = {"Authorization": "Basic " + base64.b64encode(
            ("admin:" + self.password).encode()).decode()}
        result = await self.client.post("/api/groups", json=data, headers=header)
        self.assertEqual(result.status_code, 200, result.text)
        path = "/api/groups/" + result.json()["id"]
        join = await self.client.post(path + "/join", json={"passcode": "grupo"})
        self.assertEqual(join.status_code, 200, join.text)
        return path, {"Authorization": "Bearer " + join.json()["token"]}, data, header

    async def test_cycle_and_retries(self):
        for size in [2, 3, 49]:
            path, auth, data, admin = await self.create(size)
            members = (await self.client.get(path + "/players", headers=auth)).json()
            mapping = {}
            for p in members:
                result = await self.client.post(path + "/players/" + p["id"] + "/reveal",
                                                headers=auth, json={"action": "open"})
                self.assertEqual(set(result.json()), {"recipient"})
                mapping[p["name"]] = result.json()["recipient"]
            current = members[0]["name"]
            visited = set()
            for _ in range(size):
                self.assertNotIn(current, visited)
                visited.add(current)
                current = mapping[current]
            self.assertEqual(current, members[0]["name"])
            self.assertEqual(len(visited), size)
            repeat = await self.client.post("/api/groups", headers=admin, json=data)
            self.assertEqual(repeat.json()["id"], data["request_id"])
            reopened = await self.client.post(path + "/players/" + members[0]["id"] + "/reveal",
                                              headers=auth, json={"action": "reopen"})
            self.assertEqual(reopened.json()["recipient"], mapping[members[0]["name"]])

    async def test_privacy_and_competing_claims(self):
        path, auth, _, _ = await self.create()
        other, _, _, _ = await self.create()
        self.assertEqual((await self.client.get(path + "/players")).status_code, 401)
        self.assertEqual((await self.client.get(other + "/players", headers=auth)).status_code, 401)
        self.assertEqual((await self.client.post(path + "/join", json={"passcode": "?"})).status_code, 403)
        for g in (await self.client.get("/api/groups")).json():
            self.assertEqual(set(g), {"id", "name"})
        members = (await self.client.get(path + "/players", headers=auth)).json()
        for m in members:
            self.assertEqual(set(m), {"id", "name", "state"})
        reveal = path + "/players/" + members[0]["id"] + "/reveal"
        async def claim(pin):
            return await self.client.post(reveal, headers=auth, json={"action": "protect", "pin": pin})
        pins = ["012345", "987654"]
        results = await asyncio.gather(*(claim(pin) for pin in pins))
        self.assertEqual(sorted(r.status_code for r in results), [200, 409])
        win = next(i for i, r in enumerate(results) if r.status_code == 200)
        result = await self.client.post(reveal, headers=auth, json={"action": "reopen", "pin": pins[win]})
        self.assertEqual(result.json(), results[win].json())
        for data in [{"action": "reopen"}, {"action": "reopen", "pin": pins[1-win]},
                     {"action": "open"}, {"action": "protect", "pin": "333333"}]:
            result = await self.client.post(reveal, headers=auth, json=data)
            self.assertIn(result.status_code, [403, 409])
            self.assertNotIn("recipient", result.json())
            self.assertEqual(result.headers["Cache-Control"], "no-store")
        await self.client.post(path + "/players/" + members[1]["id"] + "/reveal", headers=auth,
                               json={"action": "open"})
        roster = (await self.client.get(path + "/players", headers=auth)).json()
        self.assertEqual([p["state"] for p in roster], ["locked", "open", "new"])

    async def test_protect_previously_opened_envelope(self):
        path, auth, _, _ = await self.create()
        _, wrong_group, _, _ = await self.create()
        players = (await self.client.get(path + "/players", headers=auth)).json()
        member = path + "/players/" + players[0]["id"]
        protect, reveal = member + "/pin", member + "/reveal"
        pins = ["001234", "765432"]
        async def save(pin, headers):
            return await self.client.post(protect, headers=headers, json={"pin": pin})

        self.assertEqual((await save(pins[0], auth)).status_code, 409)
        opened = await self.client.post(reveal, headers=auth, json={"action": "open"})
        self.assertEqual(opened.status_code, 200)
        for headers in [{}, wrong_group]:
            self.assertEqual((await save(pins[0], headers)).status_code, 401)
        self.assertEqual((await save("12345", auth)).status_code, 422)
        claims = await asyncio.gather(*(save(pin, auth) for pin in pins))
        self.assertEqual(sorted(r.status_code for r in claims), [200, 409])
        winner = next(i for i, r in enumerate(claims) if r.status_code == 200)
        self.assertEqual(claims[winner].json(), {"state": "locked"})
        self.assertEqual((await save(pins[1-winner], auth)).status_code, 409)
        for data in [{"action": "reopen"}, {"action": "reopen", "pin": pins[1-winner]}]:
            self.assertEqual((await self.client.post(reveal, headers=auth, json=data)).status_code, 403)
        unlocked = await self.client.post(reveal, headers=auth, json={"action": "reopen", "pin": pins[winner]})
        self.assertEqual(unlocked.json(), opened.json())
        roster = (await self.client.get(path + "/players", headers=auth)).json()
        self.assertEqual([p["state"] for p in roster], ["locked", "new", "new"])

    async def test_validation_and_rate_limit(self):
        path, _, data, admin = await self.create()
        for names in [["Ana"], [str(i) for i in range(50)], ["Ágata", "A\u0301gata "], [" ", "B"]]:
            result = await self.client.post("/api/groups", headers=admin, json={**data, "players": names})
            self.assertEqual(result.status_code, 422)
        for _ in range(8):
            response = await self.client.post(path + "/join", json={"passcode": "errado"})
        self.assertEqual(response.status_code, 429)
        self.assertIn("Retry-After", response.headers)
        self.assertEqual((await self.client.post(path + "/join", json={"passcode":"grupo"})).status_code, 429)
        self.assertEqual((await self.client.post("/api/groups", json=data)).status_code, 403)
