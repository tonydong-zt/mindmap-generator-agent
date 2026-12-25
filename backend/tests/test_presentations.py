import base64
import hmac
import json
import shutil
import time
from threading import Event

from fastapi.testclient import TestClient
from pydantic import SecretStr

from backend.mindmap import presentations
from backend.mindmap.app import create_app
from backend.mindmap.config import Settings
from backend.mindmap.store import Document, Job, MindMap, Revision, Source, Store
from .fixtures import write_preview_docx, write_preview_pptx, write_text_pdf
from .test_workflow import ScriptedDeepSeek, post_job


def await_status(client: TestClient, endpoint: str, field: str, success: str) -> dict:
    for _ in range(250):
        response = client.get(endpoint)
        assert response.status_code == 200
        value = response.json()
        assert value[field] != "failed", value
        if value[field] == success:
            return value
        time.sleep(0.02)
    raise AssertionError(f"{field} did not reach {success}")


def test_standalone_import_search_and_preview(tmp_path, monkeypatch):
    source = tmp_path / "course.pptx"
    write_preview_pptx(source)
    entered, finish = Event(), Event()
    conversions = []

    def convert(source_path, output_path, config):
        conversions.append(source_path)
        entered.set()
        assert finish.wait(5)
        write_text_pdf(output_path)

    monkeypatch.setattr(presentations, "convert_deck", convert)
    app = create_app(Settings(mindmap_data_dir=tmp_path / "data"), ScriptedDeepSeek)
    with TestClient(app) as client:
        response = client.post("/api/presentations", files={"files": ("课程.pptx", source.read_bytes())})
        assert response.status_code == 202
        identifier = response.json()[0]["id"]
        endpoint = f"/api/presentations/{identifier}"
        deck = await_status(client, endpoint, "index_status", "ready")
        assert deck["page_count"] == 4
        assert [(slide["page"], slide["section"], slide["hidden"]) for slide in deck["slides"]] == [
            (1, "水的补给", False), (2, "水的补给", True), (3, "水的汇集", False), (4, "水的汇集", False),
        ]
        assert deck["slides"][2]["title"] == "幻灯片 3"
        search = client.get("/api/presentations/search", params={"q": "河流 汇集", "deck_id": identifier}).json()
        assert [(hit["deck_id"], hit["page"]) for hit in search] == [(identifier, 4)]
        hidden = client.get("/api/presentations/search", params={"q": "地下"}).json()
        assert [hit["page"] for hit in hidden] == [2]
        assert client.get("/api/presentations/search", params={"q": "%"}).json() == []
        assert client.get(f"/api/documents/{identifier}").content == source.read_bytes()
        assert client.get("/api/jobs").json() == []
        assert app.state.workspaces.get().model.stages == []
        try:
            assert client.post(f"{endpoint}/preview").json()["status"] == "rendering"
            assert entered.wait(3)
            assert client.post(f"{endpoint}/preview").json()["status"] == "rendering"
            assert client.delete(endpoint).status_code == 409
        finally:
            finish.set()
        await_status(client, endpoint, "preview_status", "ready")
        assert client.post(f"{endpoint}/preview").json()["status"] == "ready"
        assert len(conversions) == 1
        partial = client.get(f"{endpoint}/preview", headers={"Range": "bytes=0-4"})
        assert partial.status_code == 206 and partial.content == b"%PDF-"
        assert client.delete(endpoint).status_code == 200
        assert client.get(endpoint).status_code == 404
        assert client.get("/api/presentations/search", params={"q": "地下"}).json() == []
        assert not (tmp_path / "data" / "uploads" / f"{identifier}.pptx").exists()
        assert not (tmp_path / "data" / "presentation-previews" / f"{identifier}.pdf").exists()


def test_delete_map_and_linked_courseware(tmp_path):
    config = Settings(mindmap_data_dir=tmp_path / "data")
    pdf = tmp_path / "water.pdf"
    write_text_pdf(pdf)
    with TestClient(create_app(config, ScriptedDeepSeek)) as client:
        job = post_job(client, pdf, pdf)
        first, second = job["map_ids"]
        decks = client.get("/api/presentations").json()
        by_map = {deck["maps"][0]["id"]: deck["id"] for deck in decks}
        for identifier in by_map.values():
            await_status(client, f"/api/presentations/{identifier}", "index_status", "ready")
        assert client.delete(f"/api/maps/{first}?revision=2").status_code == 409
        assert client.delete(f"/api/maps/{first}?revision=1").status_code == 200
        assert client.get(f"/api/maps/{first}").status_code == 404
        assert client.get(f"/api/documents/{by_map[first]}").status_code == 200
        assert client.get(f"/api/jobs/{job['id']}").json()["map_ids"] == [second]
        endpoint = f"/api/presentations/{by_map[second]}"
        assert client.delete(endpoint).status_code == 409
        assert client.delete(endpoint, params={"map_ids": first}).status_code == 409
        assert client.get(f"/api/maps/{second}").status_code == 200
        assert client.delete(endpoint, params={"map_ids": second}).status_code == 200
        assert client.get(f"/api/jobs/{job['id']}").json()["map_ids"] == []
        assert client.get(f"/api/documents/{by_map[second]}").status_code == 404
        assert client.get("/api/maps").json() == []
        assert client.delete(f"/api/presentations/{by_map[first]}").status_code == 200
        with client.app.state.workspaces.get().store.session() as session:
            assert not session.query(Document).count()
            assert not session.query(Source).count()
            assert not session.query(Revision).count()
    with TestClient(create_app(config, ScriptedDeepSeek)) as client:
        assert client.get("/api/presentations").json() == []
        assert client.get("/api/maps").json() == []


def test_backfill_preserves_legacy_source_pages(tmp_path):
    config = Settings(mindmap_data_dir=tmp_path)
    store = Store(tmp_path)
    write_preview_pptx(store.uploads / "legacy.pptx")
    root = {"id": "root", "title": "既有导图", "sources": ["legacy-1"], "children": []}
    with store.session.begin() as session:
        session.add(Job(id="job", options={}, total=1, status="completed"))
        session.flush()
        session.add(Document(id="legacy", job_id="job", name="旧课件.pptx", kind="pptx"))
        session.flush()
        session.add(Source(id="legacy-1", document_id="legacy", locator="幻灯片 4", page=4,
                           text="旧版 OCR 已发现的关键词", ocr=True))
        session.add(MindMap(id="map", job_id="job", title="既有导图", preferences={}, document_ids=["legacy"],
                            warnings=[], content={"root": root, "positions": {}, "collapsed": []}))
    store.engine.dispose()
    with TestClient(create_app(config, ScriptedDeepSeek)) as client:
        detail = await_status(client, "/api/presentations/legacy", "index_status", "ready")
        assert detail["slides"][3]["title"] == "地表径流"
        result = client.get("/api/presentations/search", params={"q": "旧版"}).json()
        assert result[0]["deck_id"] == "legacy" and result[0]["page"] == 4
        assert client.get("/api/maps/map/sources").json()[0]["page"] == 4
        assert client.get("/api/maps/map").json()["content"]["root"] == root


def test_library_pdf_original_range_and_word_locators(tmp_path):
    config = Settings(mindmap_data_dir=tmp_path / "data")
    pdf, word = tmp_path / "water.pdf", tmp_path / "water.docx"
    write_text_pdf(pdf)
    write_preview_docx(word)
    store = Store(config.mindmap_data_dir)
    shutil.copyfile(word, store.uploads / "legacyword.docx")
    with store.session.begin() as session:
        session.add(Job(id="oldjob", options={}, total=1, status="completed"))
        session.flush()
        session.add(Document(id="legacyword", job_id="oldjob", name=word.name, kind="docx"))
        session.flush()
        session.add(Source(id="old-ref", document_id="legacyword", locator="地下蓄水 · 表格 1", page=None,
                           text="饱和含水层 | 岩石孔隙", ocr=False))
        session.add(MindMap(id="oldmap", job_id="oldjob", title="既有 Word 导图", preferences={},
                            document_ids=["legacyword"], warnings=[],
                            content={"root": {"id": "root", "title": "既有 Word 导图", "sources": ["old-ref"], "children": []}}))
    store.engine.dispose()
    with TestClient(create_app(config, ScriptedDeepSeek)) as client:
        response = client.post("/api/presentations", files={"files": (pdf.name, pdf.read_bytes())})
        assert response.status_code == 202
        identifier = response.json()[0]["id"]
        endpoint = f"/api/presentations/{identifier}"
        assert await_status(client, endpoint, "index_status", "ready")["kind"] == "pdf"
        assert client.post(f"{endpoint}/preview").json()["status"] == "ready"
        assert client.get(f"{endpoint}/preview").content == pdf.read_bytes()
        partial = client.get(f"{endpoint}/preview", headers={"Range": "bytes=0-4"})
        assert partial.status_code == 206 and partial.content == b"%PDF-"
        assert client.get("/api/presentations/search", params={"q": "evaporation"}).json()[0]["page"] == 1

        detail = await_status(client, "/api/presentations/legacyword", "index_status", "ready")
        assert detail["kind"] == "docx"
        refs = client.get("/api/maps/oldmap/sources").json()
        locator = next(item for item in detail["slides"] if item["title"] == refs[0]["locator"])
        assert locator["anchor"] == "MindMaplegacywordB6"
        matches = client.get("/api/presentations/search", params={"q": "岩石孔隙"}).json()
        assert [(hit["kind"], hit["page"]) for hit in matches] == [("docx", 6)]
        assert client.get("/api/documents/legacyword").content == word.read_bytes()
        assert client.get("/api/maps/oldmap").json()["revision"] == 1


def test_ppt_player_signs_a_read_only_session_for_the_saved_original(tmp_path):
    source = tmp_path / "stored.pptx"
    write_preview_pptx(source)
    secret = "onlyoffice-test-key"
    config = Settings(mindmap_data_dir=tmp_path / "data", onlyoffice_jwt_secret=SecretStr(secret))
    with TestClient(create_app(config, ScriptedDeepSeek)) as client:
        imported = client.post("/api/presentations", files={"files": (source.name, source.read_bytes())})
        identifier = imported.json()[0]["id"]
        response = client.get(f"/api/presentations/{identifier}/player")
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        assert secret not in response.text
        data = response.json()
        assert data["script_url"].endswith("/web-apps/apps/api/documents/api.js")
        settings = data["config"]
        head, payload, signature = settings.pop("token").split(".")
        expected = hmac.digest(secret.encode(), f"{head}.{payload}".encode(), "sha256")
        assert base64.urlsafe_b64decode(signature + "=") == expected
        assert json.loads(base64.urlsafe_b64decode(payload + "==")) == settings
        assert settings["editorConfig"]["mode"] == "view"
        assert settings["editorConfig"]["customization"]["macrosMode"] == "disable"
        assert settings["document"]["permissions"]["edit"] is False
        assert settings["document"]["url"].endswith(f"/api/documents/{identifier}")
        assert client.get(f"/api/documents/{identifier}").content == source.read_bytes()
        assert client.get(f"/api/presentations/{identifier}").json()["preview_status"] == "idle"

        pdf = tmp_path / "test.pdf"
        write_text_pdf(pdf)
        imported = client.post("/api/presentations", files={"files": (pdf.name, pdf.read_bytes())})
        pdf_id = imported.json()[0]["id"]
        assert client.get(f"/api/presentations/{pdf_id}/player").status_code == 415

    with TestClient(create_app(Settings(mindmap_data_dir=config.mindmap_data_dir,
                                       onlyoffice_jwt_secret=SecretStr("")), ScriptedDeepSeek)) as client:
        assert client.get(f"/api/presentations/{identifier}/player").status_code == 503
