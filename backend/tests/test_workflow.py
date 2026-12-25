import json
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.mindmap import documents, knowledge
from backend.mindmap.agent import draft_from_points
from backend.mindmap.app import create_app
from backend.mindmap.config import Settings
from backend.mindmap.deepseek import DeepSeek, ModelError, ModelOutputError
from backend.mindmap.schema import ExtractedPoint, Extraction, GeneratedNode, Point, Preferences, validate_tree, walk
from backend.mindmap.store import Job, Store
from .fixtures import make_fixtures


class ScriptedDeepSeek:
    def __init__(self, store, config):
        self.client = httpx.Client()
        self.configured = True
        self.stages = []
        self.invalid_reference = False

    def request(self, job_id, stage, prompt, data, contract, max_tokens):
        self.stages.append(stage)
        if stage == "extract":
            value = {"points": [{"title": "Evaporation", "body": "Heat turns liquid water into vapor.",
                                 "sources": ["invalid" if self.invalid_reference else data["evidence"][0]["id"]]}]}
        elif stage == "build":
            point = {"title": "Evaporation", "point_ids": [data["points"][0]["id"]]}
            value = {"root": {**point, "children": [{**point, "title": "Solar energy"}]}}
        elif stage == "review":
            draft = data["draft"]
            value = {"issues": [{"node_id": draft["children"][0]["id"], "kind": "missing",
                                 "message": "Check whether the heat source is clear.", "sources": draft["sources"]}]}
        elif stage == "repair":
            branch = data["branches"][0]
            value = {"patches": [{"branch": branch["number"], "replacement": {
                "title": "Solar energy", "body": "Solar energy heats the water.",
                "point_ids": branch["tree"]["point_ids"],
            }}]}
        else:
            branch = data["branch"]
            value = {"root": {"title": "Water vapor", "body": "Vapor forms by evaporation.",
                              "sources": branch["sources"]}}
        return contract.model_validate(value)


@pytest.fixture
def fixtures(tmp_path):
    return make_fixtures(tmp_path / "courseware")


def get_job(client, job_id):
    for _ in range(300):
        result = client.get("/api/jobs/" + job_id).json()
        if result["status"] not in {"queued", "running"}:
            return result
        time.sleep(.025)
    pytest.fail("Job did not terminate")


def post_job(client, *paths: Path, mode="independent", detail="standard"):
    response = client.post("/api/jobs", files=[("files", (p.name, p.read_bytes())) for p in paths],
                           data={"mode": mode, "detail": detail})
    assert response.status_code == 202, response.text
    return get_job(client, response.json()["id"])


def test_repeated_agenda_keeps_source_pages_and_distinct_content():
    fragments = [documents.Fragment(f"d-{page}", str(page), page, "One\nTwo\nThree") for page in range(1, 4)]
    fragments += [documents.Fragment("d-4", "4", 4, "One\nTwo\nFour")]
    assert documents.outline(fragments) == ["One", "Two", "Three"]
    assert [item.id for chunk in documents.chunks(fragments) for item in chunk] == ["d-1", "d-4"]
    assert len(fragments) == 4


def test_compact_tree_retains_formulas_and_deduplicates_headings():
    points = knowledge.integrate([
        ExtractedPoint(title="Rates", path=["Rates"], body="First", latex="x+y", sources=["d-1"]),
        ExtractedPoint(title="Rate", body="Second", latex="x-y", sources=["d-2"]),
    ])
    plan = GeneratedNode(kind="group", title="Rates", children=[
        GeneratedNode(title="Rates", point_ids=["p1"]),
        GeneratedNode(title="Rate", point_ids=["p2"]),
        GeneratedNode(title="Rate", point_ids=["p2"]),
    ])
    root = knowledge.materialize(knowledge.compact(plan, points, 4), points, {}, hydrate=True)
    assert root.latex == "x+y" and root.sources == ["d-1"]
    assert len(root.children) == 1 and root.children[0].latex == "x-y"
    assert root.children[0].sources == ["d-2"]


def test_draft_covers_late_sections_before_exhausting_limit():
    points = [ExtractedPoint(title=f"Topic {i}", path=["First"], body="Detail", sources=[f"d-{i}"])
              for i in range(45)]
    points += [ExtractedPoint(title=title, path=["Last"], body="Detail", sources=["d-50"])
               for title in ("A", "B")]
    indexed = knowledge.integrate(points)
    root, _ = draft_from_points({"groups": [("chapter.pptx", [])], "points": list(indexed.values()),
                                  "options": Preferences(detail="concise")})
    assert [child.title for child in root.children] == ["First", "Last"]
    assert [child.title for child in root.children[1].children] == ["A", "B"]
    validate_tree(root, {f"d-{i}" for i in range(51)}, "concise")


def test_repair_cannot_remove_other_branches_as_duplicates(tmp_path, fixtures):
    class BadRepair(ScriptedDeepSeek):
        def request(self, job_id, stage, prompt, data, contract, max_tokens):
            if stage == "extract":
                value = {"points": [{"title": "Topics", "members": ["One", "Two"],
                                     "sources": [data["evidence"][0]["id"]]}]}
            elif stage == "build":
                value = {"root": {"title": "Topics", "kind": "group", "children": [
                    {"title": "One", "point_ids": ["p2"]}, {"title": "Two", "point_ids": ["p3"]}]}}
            elif stage == "review":
                value = {"issues": [{"kind": "duplicate", "node_id": data["draft"]["id"],
                                     "message": "Check branch", "point_ids": ["p3"]}]}
            else:
                value = {"patches": [{"branch": 1, "replacement": {"title": "One", "point_ids": ["p2"]}}]}
            return contract.model_validate(value)

    app = create_app(Settings(mindmap_data_dir=tmp_path / "data"), BadRepair)
    with TestClient(app) as client:
        job = post_job(client, fixtures["text"])
        record = client.get("/api/maps/" + job["map_ids"][0]).json()
        assert [child["title"] for child in record["content"]["root"]["children"]] == ["One", "Two"]
        assert any("修正遗漏已有知识点" in message for message in record["warnings"])


def test_classification_and_formula_identity():
    points = knowledge.integrate([
        ExtractedPoint(title="Methods", members=["A", "B"], sources=["d-1"]),
        ExtractedPoint(title="A", path=["Methods"], body="Rule", latex="x+y", sources=["d-2"]),
        ExtractedPoint(title="A", path=["Methods"], body="Rule", latex="x-y", sources=["d-3"]),
        ExtractedPoint(title="B", path=["Methods"], sources=["other-1"]),
    ])
    assert [p.title for p in points.values()] == ["Methods", "A", "A", "Methods", "B", "B"]
    assert points["p2"].sources == ["d-2", "d-1"]
    assert points["p3"].latex == "x-y"
    assert points["p4"].sources == ["other-1"]
    assert points["p6"].sources == ["d-1"]
    with pytest.raises(ModelOutputError):
        knowledge.materialize(GeneratedNode(title="Invalid", point_ids=["p99"]), points, {})


def test_group_coverage_requires_matching_members_and_preserves_claims():
    points = knowledge.integrate([
        ExtractedPoint(title="Stages", members=["Start", "End"], sources=["d-1"]),
        ExtractedPoint(title="Start", path=["Stages"], body="Check the equipment.", sources=["d-2"]),
    ])
    model = GeneratedNode(kind="group", title="Stages", children=[
        GeneratedNode(title="Start", point_ids=["p2"]), GeneratedNode(title="End", point_ids=["p3"]),
    ])
    mapping = {}
    root = knowledge.materialize(model, points, mapping)
    assert not root.sources and not mapping[root.id]
    assert not knowledge.coverage(root, points, mapping)
    summary = model.model_copy(update={"kind": "content", "point_ids": ["p1"], "body": "Start and End"})
    assert knowledge.materialize(summary, points, {}).kind == "group"
    root.children.pop()
    assert knowledge.coverage(root, points, mapping) == [
        {"point_id": "p1", "problem": "missing"}, {"point_id": "p3", "problem": "missing"},
        {"node_id": root.children[0].id, "problem": "check_parent", "point_id": "p2"},
    ]
    with pytest.raises(ModelOutputError):
        knowledge.materialize(model.model_copy(update={"children": model.children[:1]}), points, {}, is_root=False)
    for extra in ({"body": "Claim"}, {"latex": "x"}, {"point_ids": ["p1"]}):
        with pytest.raises(ValueError):
            GeneratedNode(kind="group", title="Stages", **extra)
    with pytest.raises(ValueError):
        GeneratedNode(title="Start")
    points["p1"].body = "The order matters."
    assert knowledge.materialize(summary, points, {}).kind == "content"
    root = knowledge.materialize(model, points, mapping)
    assert {"point_id": "p1", "problem": "missing"} in knowledge.coverage(root, points, mapping)


def test_group_member_resolves_unique_heading_without_duplicate():
    points = knowledge.integrate([
        ExtractedPoint(title="Overview", members=["Setup", "Results"], sources=["d-1"]),
        ExtractedPoint(title="Setup", path=["Procedure"], body="Prepare tools.", sources=["d-2"]),
        ExtractedPoint(title="Setup", path=["Other"], body="Other tools.", sources=["e-1"]),
    ])
    matches = [point for point in points.values() if point.title == "Setup"]
    assert len(matches) == 2
    assert matches[0].sources == ["d-2", "d-1"]
    assert matches[1].sources == ["e-1"]


def test_missing_member_repaired_without_changing_saved_contract(tmp_path, fixtures):
    class MissingMember(ScriptedDeepSeek):
        def request(self, job_id, stage, prompt, data, contract, max_tokens):
            self.stages.append(stage)
            if stage == "extract":
                value = {"points": [{"title": "Methods", "members": ["A", "B"],
                                     "sources": [data["evidence"][0]["id"]]}]}
            elif stage == "build":
                value = {"root": {"kind": "group", "title": "Methods",
                                  "children": [{"title": "A", "point_ids": ["p2"]}]}}
            elif stage == "review":
                value = {"issues": []}
            else:
                branch = data["branches"][0]
                assert {point["id"] for point in branch["points"]} == {"p1", "p2", "p3"}
                value = {"patches": [{"branch": 1, "replacement": {
                    "kind": "group", "title": "Methods",
                    "children": [{"title": "A", "point_ids": ["p2"]}, {"title": "B", "point_ids": ["p3"]}],
                }}]}
            return contract.model_validate(value)

    app = create_app(Settings(mindmap_data_dir=tmp_path / "data"), MissingMember)
    with TestClient(app) as client:
        job = post_job(client, fixtures["text"])
        assert job["status"] == "completed", job
        record = client.get("/api/maps/" + job["map_ids"][0]).json()
        root = record["content"]["root"]
        assert [child["title"] for child in root["children"]] == ["A", "B"]
        assert root["kind"] == "group" and not root["sources"]
        assert all(child["sources"] for child in root["children"])
        assert "point_ids" not in str(root)
        assert not record["warnings"]
        assert app.state.workspaces.get().model.stages == ["extract", "build", "review", "repair", "review"]


def test_documents_and_ocr_fallback(fixtures, monkeypatch):
    settings = Settings()
    monkeypatch.setattr(documents, "ocr", lambda image, config: "降水 Precipitation")
    pdf, _ = documents.parse(fixtures["text"], "pdf", "pdf", settings)
    scan, _ = documents.parse(fixtures["scan"], "pdf", "scan", settings)
    ppt, _ = documents.parse(fixtures["pptx"], "pptx", "ppt", settings)
    doc, _ = documents.parse(fixtures["docx"], "docx", "doc", settings)
    assert pdf[0].page == 1 and "Evaporation" in pdf[0].text
    assert scan[0].ocr and "降水" in scan[0].text
    assert any(source.ocr and "Precipitation" in source.text for source in ppt)
    assert any("段落" in source.locator and source.page is None for source in doc)
    assert any("Cooling | Cloud formation" in source.text for source in doc)

    def failure(*_):
        raise documents.DocumentError("OCR 故障")

    monkeypatch.setattr(documents, "ocr", failure)
    items, warnings = documents.parse(fixtures["pptx"], "pptx", "partial", settings)
    assert items and warnings and "OCR 故障" in warnings[0]
    with pytest.raises(documents.DocumentError, match="没有可提取"):
        documents.parse(fixtures["scan"], "pdf", "bad", settings)
    blank_doc = fixtures["docx"].with_name("blank.docx")
    from docx import Document
    Document().save(blank_doc)
    with pytest.raises(documents.DocumentError, match="没有可提取"):
        documents.parse(blank_doc, "docx", "blank", settings)


def test_job_repair_limit_and_versions(tmp_path, fixtures):
    app = create_app(Settings(mindmap_data_dir=tmp_path / "data"), ScriptedDeepSeek)
    with TestClient(app) as client:
        job = post_job(client, fixtures["text"])
        assert job["status"] == "completed", job
        assert app.state.workspaces.get().model.stages == ["extract", "build", "review", "repair", "review", "repair", "review"]
        events = client.get(f"/api/jobs/{job['id']}/events")
        assert events.headers["content-type"].startswith("text/event-stream")
        assert json.loads(events.text.removeprefix("data: "))["status"] == "completed"

        map_id = job["map_ids"][0]
        path = f"/api/maps/{map_id}"
        record = client.get(path).json()
        assert len(record["warnings"]) == 1
        originals = client.get(f"{path}/sources").json()
        assert originals[0]["filename"] == fixtures["text"].name
        content = record["content"]
        node_id = content["root"]["children"][0]["id"]
        proposal = client.post(f"{path}/ai", json={"revision": 1, "node_id": node_id, "instruction": "Simplify"}).json()
        assert proposal["branch"]["id"] == node_id and proposal["branch"]["title"] == "Water vapor"
        assert client.get(path).json()["revision"] == 1

        content["root"]["title"] = "Edited"
        content["root"]["latex"] = "Q=mc\\Delta T"
        content["positions"][node_id] = {"x": 42, "y": 90}
        payload = {"revision": 1, **content}
        assert client.put(path, json=payload).json()["revision"] == 2
        assert client.put(path, json=payload).status_code == 409
        assert client.post(f"{path}/ai", json={"revision": 1, "node_id": node_id, "instruction": "Stale"}).status_code == 409
        assert client.post(f"{path}/versions/1/restore", json={"revision": 2}).json()["title"] == "Evaporation"
        assert [row["revision"] for row in client.get(f"{path}/versions").json()] == [3, 2, 1]

    with TestClient(app) as client:
        assert client.get(path).json()["revision"] == 3
        assert client.get(f"{path}/sources").json() == originals


def test_partial_import_and_invalid_citations(tmp_path, fixtures):
    broken = tmp_path / "broken.docx"
    broken.write_bytes(b"bad zip")
    app = create_app(Settings(mindmap_data_dir=tmp_path / "data"), ScriptedDeepSeek)
    with TestClient(app) as client:
        job = post_job(client, fixtures["text"], broken)
        assert job["status"] == "partial" and len(job["map_ids"]) == 1
        assert job["errors"][0]["file"] == "broken.docx"
        app.state.workspaces.get().model.invalid_reference = True
        job = post_job(client, fixtures["text"], fixtures["docx"], mode="merged")
        assert job["status"] == "failed" and not job["map_ids"]
        assert "引用" in job["errors"][0]["message"]


@pytest.mark.parametrize("stage", ["extract", "build", "review", "repair"])
def test_react_retries_only_the_failed_step(tmp_path, fixtures, monkeypatch, stage):
    requests = []
    if stage == "extract":
        monkeypatch.setattr(documents, "CHUNK_CHARS", 130)

    class FaultOnce(ScriptedDeepSeek):
        def request(self, job_id, current, prompt, data, contract, max_tokens):
            requests.append((current, data, max_tokens))
            if current == stage and "server_feedback" not in data and sum(
                item[0] == stage for item in requests
            ) == (2 if stage == "extract" else 1):
                if current == "build":
                    node = {"title": "Evaporation", "point_ids": [data["points"][0]["id"]]}
                    root = node
                    for index in range(5):
                        root = {**node, "title": f"Level {index}", "children": [root]}
                    return contract.model_validate({"root": root})
                raise ModelOutputError("invalid model reply", truncated=current == "review")
            return super().request(job_id, current, prompt, data, contract, max_tokens)

    app = create_app(Settings(mindmap_data_dir=tmp_path / "data"), FaultOnce)
    with TestClient(app) as client:
        fixture = fixtures["docx"] if stage == "extract" else fixtures["text"]
        job = post_job(client, fixture, detail="concise")
        assert job["status"] == "completed", job

    [retry] = [index for index, (_, data, _) in enumerate(requests) if "server_feedback" in data]
    previous, corrected = requests[retry - 1], requests[retry]
    assert previous[0] == corrected[0] == stage
    assert previous[1] == {name: value for name, value in corrected[1].items() if name != "server_feedback"}
    if stage == "review":
        assert corrected[2] == previous[2] * 3 // 2
    if stage == "extract":
        prior_evidence = requests[0][1]["evidence"]
        assert sum(data.get("evidence") == prior_evidence for _, data, _ in requests) == 1


@pytest.mark.parametrize(("detail", "expected"), [("concise", 35), ("standard", 86), ("detailed", 154)])
def test_draft_respects_limits_and_preserves_point_order(detail, expected):
    points = [Point(title=str(i), body="definition", latex="x", sources=["source"]) for i in range(200)]
    root, included = draft_from_points({"groups": [("chapter.pptx", [])], "points": points,
                                        "options": Preferences(detail=detail)})
    validate_tree(root, {"source"}, detail)
    assert included == expected
    assert [node.title for node, _ in walk(root) if not node.children] == [str(i) for i in range(expected)]
    assert all(node.sources == ([] if node.kind == "group" else ["source"]) for node, _ in walk(root))


@pytest.mark.parametrize(("reply", "reason"), [("", "空内容"), ("{", "语法错误"), ('{"root":{}}', "字段校验失败")])
def test_build_failure_saves_grounded_pptx_draft(tmp_path, fixtures, monkeypatch, reply, reason):
    monkeypatch.setattr(documents, "ocr", lambda image, config: "Precipitation")
    calls = []

    class BrokenBuild(DeepSeek):
        def __init__(self, store, config):
            super().__init__(store, config)
            self.client.close()
            self.client = httpx.Client(transport=httpx.MockTransport(self.respond))

        def respond(self, request):
            data = json.loads(json.loads(request.content)["messages"][1]["content"])
            calls.append(data)
            content = reply
            if "evidence" in data:
                content = json.dumps({"points": [{"title": "Infiltration", "sources": [data["evidence"][0]["id"]]}]})
            return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": content}}],
                                             "usage": {"prompt_tokens": 100, "completion_tokens": 10}})

    config = Settings(mindmap_data_dir=tmp_path / "data", deepseek_api_key="unit-test")
    with TestClient(create_app(config, BrokenBuild)) as client:
        job = post_job(client, fixtures["pptx"])
        assert job["status"] == "completed", job
        path = f"/api/maps/{job['map_ids'][0]}"
        record = client.get(path).json()
        root = record["content"]["root"]
        assert root["children"][0]["title"] == "Infiltration"
        assert root["kind"] == "group" and not root["sources"]
        assert root["children"][0]["sources"] == [calls[0]["evidence"][0]["id"]]
        assert client.get(path + "/sources").json()
        assert "建树未完成" in record["warnings"][0]
        assert reason in record["warnings"][0]
        assert len(calls) == 3 and "server_feedback" in calls[-1]


@pytest.mark.parametrize("stage", ["review", "repair"])
def test_unresolved_quality_step_preserves_valid_draft(tmp_path, fixtures, stage):
    attempts = []

    class FaultAlways(ScriptedDeepSeek):
        def request(self, job_id, current, prompt, data, contract, max_tokens):
            if current == stage:
                attempts.append(current)
                raise ModelOutputError("unusable JSON")
            return super().request(job_id, current, prompt, data, contract, max_tokens)

    app = create_app(Settings(mindmap_data_dir=tmp_path / "data"), FaultAlways)
    with TestClient(app) as client:
        job = post_job(client, fixtures["text"])
        assert job["status"] == "completed", job
        record = client.get(f"/api/maps/{job['map_ids'][0]}").json()
        assert record["content"]["root"]["sources"]
        assert "已保存可编辑草稿" in " ".join(record["warnings"])
        assert attempts == [stage, stage]


def test_extraction_continues_with_grounded_points_after_recovery_budget(tmp_path, fixtures, monkeypatch):
    monkeypatch.setattr(documents, "CHUNK_CHARS", 130)
    retries = []
    submitted = []

    class Intermittent(ScriptedDeepSeek):
        def request(self, job_id, stage, prompt, data, contract, max_tokens):
            if stage == "extract":
                source = data["evidence"][0]["id"]
                if "server_feedback" in data:
                    retries.append(source)
                    if len(retries) == 2:
                        raise ModelOutputError("unusable JSON after correction")
                else:
                    submitted.append(source)
                    if len(submitted) <= 4:
                        raise ModelOutputError("unusable JSON")
            return super().request(job_id, stage, prompt, data, contract, max_tokens)

    app = create_app(Settings(mindmap_data_dir=tmp_path / "data"), Intermittent)
    with TestClient(app) as client:
        job = post_job(client, fixtures["docx"])
        assert job["status"] == "completed", job
        record = client.get(f"/api/maps/{job['map_ids'][0]}").json()
        assert len(retries) == 3 and len(submitted) >= 5
        assert retries == submitted[:3]
        assert sum("以下分块未纳入导图" in warning for warning in record["warnings"]) == 2
        assert record["content"]["root"]["sources"]


def test_map_list_keeps_creation_order_and_batch_identity(tmp_path, fixtures):
    app = create_app(Settings(mindmap_data_dir=tmp_path / "data"), ScriptedDeepSeek)
    with TestClient(app) as client:
        first = post_job(client, fixtures["text"], fixtures["docx"])
        second = post_job(client, fixtures["text"])
        original = client.get("/api/maps").json()
        assert [row["id"] for row in original] == first["map_ids"] + second["map_ids"]
        assert [row["job_id"] for row in original] == [first["id"], first["id"], second["id"]]
        assert original[0]["source_names"] == [fixtures["text"].name]
        path = f"/api/maps/{original[0]['id']}"
        content = client.get(path).json()["content"]
        content["root"]["title"] = "Changed title"
        assert client.put(path, json={**content, "revision": 1}).status_code == 200
        updated = client.get("/api/maps").json()
        assert [row["id"] for row in updated] == [row["id"] for row in original]
        assert updated[0]["title"] == "Changed title"


def test_deepseek_invalid_output_and_budget(tmp_path):
    config = Settings(mindmap_data_dir=tmp_path, mindmap_budget_yuan=2.5, deepseek_api_key="unit-test")
    store = Store(tmp_path)
    with store.session.begin() as session:
        session.add(Job(id="job", options={}, total=1))
    model = DeepSeek(store, config)
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        if len(seen) == 1:
            return httpx.Response(200, json={
                "choices": [{"finish_reason": "length", "message": {"content": "{"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 8, "prompt_cache_hit_tokens": 2},
            })
        raise httpx.ReadTimeout("request state unknown")

    model.client.close()
    with httpx.Client(transport=httpx.MockTransport(handler)) as browser:
        model.client = browser
        with pytest.raises(ModelError, match="输出限制"):
            model.request("job", "extract", "Return JSON", {}, Extraction, 100)
        assert seen[0]["thinking"] == {"type": "disabled"}
        with pytest.raises(ModelError, match="中断"):
            model.request("job", "extract", "Return JSON", {}, Extraction, 100)
        with pytest.raises(ModelError, match="预算不足"):
            model.request("job", "extract", "Return JSON", {}, Extraction, 100)
    assert len(seen) == 2

