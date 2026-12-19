import json

import httpx
from fastapi.testclient import TestClient
from pydantic import SecretStr

from backend.mindmap.app import create_app
from backend.mindmap import config as config_module
from backend.mindmap.config import Settings
from backend.mindmap.deepseek import DeepSeek, ENDPOINT
from .fixtures import write_text_pdf
from .test_workflow import ScriptedDeepSeek, get_job


def test_fresh_workspace_uses_separate_data_and_opens_without_key(tmp_path, monkeypatch):
    checkout = tmp_path / "checkout"
    app_data = tmp_path / "app-data"
    monkeypatch.setattr(config_module, "ROOT", checkout)
    monkeypatch.setattr(config_module, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(app_data))
    monkeypatch.delenv("MINDMAP_DATA_DIR", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    config = Settings(_env_file=None)
    assert config.mindmap_data_dir == app_data / "mindmap-agent"
    fixture = tmp_path / "course.pdf"
    write_text_pdf(fixture)
    files = {"files": (fixture.name, fixture.read_bytes())}
    with TestClient(create_app(config)) as client:
        health = client.get("/api/health").json()
        assert health["ok"] and not health["model_configured"]
        assert client.get("/api/settings/deepseek-key").json() == {"source": "unconfigured"}
        for endpoint in ("/api/maps", "/api/jobs", "/api/presentations"):
            assert client.get(endpoint).json() == []
        assert client.post("/api/chat", json={"question": "测试"}).status_code == 422
        assert client.post("/api/jobs", files=files).status_code == 422
        assert client.get("/api/jobs").json() == []
        assert not list((config.mindmap_data_dir / "uploads").iterdir())
        assert client.post("/api/presentations", files=files).status_code == 202

    assert (config.mindmap_data_dir / "mindmap.db").is_file()
    assert not (checkout / "data").exists()
    legacy = checkout / "data"
    legacy.mkdir(parents=True)
    (legacy / "mindmap.db").touch()
    assert Settings(_env_file=None).mindmap_data_dir == legacy
    assert Settings(_env_file=None, mindmap_data_dir=app_data).mindmap_data_dir == app_data


def test_managed_key_is_write_only_persistent_and_used_for_chat(tmp_path):
    calls = []
    custom = "test_managed_key_placeholder"
    fallback = "test_environment_placeholder"

    def model(store, config):
        provider = DeepSeek(store, config)
        provider.client.close()

        def respond(request):
            assert str(request.url) == ENDPOINT
            calls.append(request.headers["authorization"])
            content = json.dumps({"answer": "自制验收回答"}, ensure_ascii=False)
            return httpx.Response(200, json={"choices": [{"message": {"content": content}, "finish_reason": "stop"}],
                                            "usage": {"prompt_tokens": 40, "completion_tokens": 10}})

        provider.client = httpx.Client(transport=httpx.MockTransport(respond))
        return provider

    config = Settings(mindmap_data_dir=tmp_path, deepseek_api_key=SecretStr(fallback))
    app = create_app(config, model)
    route = "/api/settings/deepseek-key"
    question = {"question": "测试学习问答"}
    with TestClient(app) as client:
        assert client.get(route).json() == {"source": "environment"}
        assert client.put(route, json={"key": custom}, headers={"Origin": "https://other.example"}).status_code == 403
        invalid = client.put(route, json={"key": "invalid value that must not be echoed"})
        assert invalid.status_code == 422 and "must not be echoed" not in invalid.text
        saved = client.put(route, json={"key": custom})
        assert saved.json() == {"source": "custom"} and custom not in saved.text
        assert saved.headers["cache-control"] == "no-store"
        assert client.post("/api/chat", json=question).json() == {"answer": "自制验收回答"}
        assert client.get("/api/jobs").json() == []
        assert client.get("/api/usage").json()["items"][0]["stage"] == "chat"

    with TestClient(app) as client:
        assert client.get(route).json() == {"source": "custom"}
        assert client.delete(route).json() == {"source": "environment"}
        assert client.post("/api/chat", json=question).status_code == 200
    assert calls == ["Bearer " + custom, "Bearer " + fallback]
    assert not (tmp_path / ".env").exists()


def test_attachment_focus_and_selected_map_context(tmp_path):
    fixture = tmp_path / "course.pdf"
    write_text_pdf(fixture)
    requests = []

    class CaptureModel(ScriptedDeepSeek):
        def request(self, job_id, stage, prompt, data, contract, max_tokens):
            requests.append((stage, data))
            if stage == "chat":
                return contract(answer="根据当前节点解释。")
            return super().request(job_id, stage, prompt, data, contract, max_tokens)

    app = create_app(Settings(mindmap_data_dir=tmp_path / "data"), CaptureModel)
    with TestClient(app) as client:
        response = client.post("/api/jobs", files={"files": (fixture.name, fixture.read_bytes())},
                               data={"focus": "侧重蒸发过程"})
        assert response.status_code == 202
        job = get_job(client, response.json()["id"])
        map_id = job["map_ids"][0]
        map_url = f"/api/maps/{map_id}"
        root = client.get(map_url).json()["content"]["root"]
        answer = client.post("/api/chat", json={"question": "太阳能的作用是什么？", "map_id": map_id,
                                                "node_id": root["children"][0]["id"]})
        assert answer.json() == {"answer": "根据当前节点解释。"}
        assert client.get(map_url).json()["revision"] == 1
    assert [data["focus"] for stage, data in requests if stage in {"extract", "build"}] == ["侧重蒸发过程"] * 2
    data = requests[-1][1]["map"]
    assert data["branch"] == "Solar energy"
    assert data["evidence"][0]["location"] == "第 1 页"
