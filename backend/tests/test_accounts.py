import sqlite3
from contextlib import ExitStack, closing

from fastapi.testclient import TestClient
from pydantic import SecretStr

from backend.mindmap.accounts import SESSION_COOKIE
from backend.mindmap.app import create_app
from backend.mindmap.config import Settings
from .fixtures import write_text_pdf
from .test_workflow import ScriptedDeepSeek, post_job


def test_account_authentication_and_workspace_isolation(tmp_path):
    origin = "https://localhost"
    config = Settings(mindmap_account_origin=origin, mindmap_data_dir=tmp_path / "server",
                      deepseek_api_key=SecretStr("fixture_server_key"))
    app = create_app(config, ScriptedDeepSeek)
    fixture = tmp_path / "private-course.pdf"
    write_text_pdf(fixture)
    alice = {"username": "Alice", "password": "fixture Alice password"}
    bob = {"username": "Bob", "password": "fixture Bob password"}

    with ExitStack() as stack:
        owner = stack.enter_context(TestClient(app, base_url=origin, headers={"Origin": origin}))
        visitor = TestClient(app, base_url=origin, headers={"Origin": origin})
        stack.callback(visitor.close)
        assert visitor.get("/api/auth/session").json() == {"enabled": True, "username": None}
        assert visitor.get("/api/maps").status_code == 401
        assert visitor.post("/api/auth/register", json=bob, headers={"Origin": "https://elsewhere.test"}).status_code == 403

        created = owner.post("/api/auth/register", json=alice)
        assert created.json() == {"enabled": True, "username": "Alice"}
        for attribute in ("HttpOnly", "Secure", "SameSite=strict"):
            assert attribute in created.headers["set-cookie"]
        assert visitor.post("/api/auth/register", json={**alice, "username": "ALICE"}).status_code == 409
        assert visitor.post("/api/auth/register", json=bob).status_code == 200
        assert owner.get("/api/settings/deepseek-key").json() == {"source": "unconfigured"}
        assert owner.put("/api/settings/deepseek-key", json={"key": "fixture_account_key"}).status_code == 200
        assert visitor.get("/api/settings/deepseek-key").json() == {"source": "unconfigured"}

        job = post_job(owner, fixture)
        map_id = job["map_ids"][0]
        deck_id = owner.get("/api/presentations").json()[0]["id"]
        assert owner.get(f"/api/documents/{deck_id}").content == fixture.read_bytes()
        assert owner.post(f"/api/presentations/{deck_id}/preview").status_code == 202
        assert owner.get(f"/api/presentations/{deck_id}/preview").status_code == 200
        assert owner.get(f"/api/jobs/{job['id']}/events").status_code == 200
        assert visitor.get("/api/maps").json() == []
        assert visitor.get("/api/jobs").json() == []
        assert visitor.get("/api/presentations").json() == []
        for path in (f"/maps/{map_id}", f"/maps/{map_id}/sources", f"/maps/{map_id}/versions",
                     f"/jobs/{job['id']}", f"/jobs/{job['id']}/events", f"/documents/{deck_id}",
                     f"/presentations/{deck_id}", f"/presentations/{deck_id}/preview"):
            assert visitor.get("/api" + path).status_code == 404
        assert visitor.post(f"/api/presentations/{deck_id}/preview").status_code == 404

        expired_token = owner.cookies.get(SESSION_COOKIE)
        assert owner.post("/api/auth/logout").json()["username"] is None
        owner.cookies.set(SESSION_COOKIE, expired_token)
        assert owner.get("/api/maps").status_code == 401
        owner.cookies.clear()
        assert owner.post("/api/auth/login", json={**alice, "password": bob["password"]}).status_code == 401
        assert owner.post("/api/auth/login", json=alice).status_code == 200
        assert owner.get(f"/api/maps/{map_id}").status_code == 200

    with TestClient(create_app(config, ScriptedDeepSeek), base_url=origin, headers={"Origin": origin}) as restarted:
        assert restarted.post("/api/auth/login", json=alice).status_code == 200
        assert restarted.get(f"/api/maps/{map_id}").status_code == 200
    with closing(sqlite3.connect(config.mindmap_data_dir / "accounts.db")) as db:
        encoded = db.execute("SELECT password_hash FROM accounts WHERE username = 'Alice'").fetchone()[0]
        assert encoded.startswith("$argon2id$")
        assert alice["password"] not in encoded
