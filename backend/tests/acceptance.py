"""Opt-in paid smoke test against a running MindMap Agent, from the project root."""

import argparse
import json
from pathlib import Path

import httpx

from .fixtures import font_file, make_fixtures

DONE = {"completed", "partial", "failed", "interrupted"}


def call(response):
    response.raise_for_status()
    return response.json()


def submit(client, paths, language, mode):
    files = [("files", (path.name, path.read_bytes())) for path in paths]
    accepted = call(client.post("/api/jobs", files=files, data={
        "language": language, "mode": mode, "detail": "concise",
    }))
    stages = []
    events = 0
    with client.stream("GET", f"/api/jobs/{accepted['id']}/events") as stream:
        stream.raise_for_status()
        for line in stream.iter_lines():
            if not line.startswith("data: "):
                continue
            job = json.loads(line[6:])
            events += 1
            if job["stage"] not in stages:
                stages.append(job["stage"])
            if job["status"] in DONE:
                break
    job = call(client.get(f"/api/jobs/{accepted['id']}"))
    result = {
        "id": job["id"], "status": job["status"], "map_ids": job["map_ids"],
        "stages_observed": stages, "sse_events": events, "errors": job["errors"],
    }
    return result


def run(output, base_url, resume=False):
    files = make_fixtures(output / "courseware")
    report = {"base_url": base_url, "chinese_fixture": font_file() is not None, "jobs": []}
    report_path = output / "api-results.json"
    previous = json.loads(report_path.read_text(encoding="utf-8")) if resume and report_path.is_file() else {}
    completed = {item["scenario"]: item for item in previous.get("jobs", []) if item["status"] == "completed"}
    with httpx.Client(base_url=base_url.rstrip("/"), timeout=160, trust_env=False) as client:
        health = call(client.get("/api/health"))
        assert health["model_configured"], "DeepSeek is not configured"
        assert health["ocr_available"], "Tesseract is not available"
        try:
            scenarios = [
                ("single_scan", [files["scan"]], "zh", "independent", 1),
                ("independent", [files["pptx"], files["docx"]], "en", "independent", 2),
                ("merged", [files["text"], files["docx"], files["pptx"]], "zh", "merged", 1),
            ]
            for name, paths, language, mode, expected in scenarios:
                item = completed.get(name)
                if item:
                    persisted = call(client.get(f"/api/jobs/{item['id']}"))
                    assert persisted["status"] == "completed", "Saved job did not complete on this deployment"
                else:
                    item = submit(client, paths, language, mode)
                item["scenario"] = name
                report["jobs"].append(item)
                print(f"{name}: {item['status']}; progress events {item['sse_events']}", flush=True)
                assert item["status"] == "completed" and len(item["map_ids"]) == expected, item
                assert item["sse_events"] >= 2, item
                map_sources = [call(client.get(f"/api/maps/{map_id}/sources")) for map_id in item["map_ids"]]
                item["source_locators"] = [[source["locator"] for source in refs] for refs in map_sources]
                if name == "single_scan":
                    text = " ".join(repr(source["text"]) for source in map_sources[0] if source["ocr"])
                    assert "Surface Runoff" in text and ("地表向低处流动" in text or not report["chinese_fixture"]), text
                if name == "independent":
                    assert any(source["ocr"] and "precipitation" in source["text"].lower() for source in map_sources[0])
                    assert any("段落" in source["locator"] for source in map_sources[1])
                if name == "merged":
                    assert len({source["filename"] for source in map_sources[0]}) == 3

            map_id = report["jobs"][-1]["map_ids"][0]
            record = call(client.get(f"/api/maps/{map_id}"))
            root = record["content"]["root"]
            assert root["children"], "The merged map has no branches"
            selected = root["children"][0]
            proposal = call(client.post(f"/api/maps/{map_id}/ai", json={
                "revision": record["revision"], "node_id": selected["id"],
                "instruction": "用一句简明中文说明该分支的核心知识，保留已有来源。",
            }))
            assert proposal["branch"]["id"] == selected["id"]
            assert call(client.get(f"/api/maps/{map_id}"))["revision"] == record["revision"]
            report["ai_preview"] = {"map_id": map_id, "target_id": selected["id"], "revision": proposal["revision"]}
            print(f"ai_preview: completed; browser test map {map_id}", flush=True)
        finally:
            verified_ids = {job["id"] for job in report["jobs"]}
            ledger = call(client.get("/api/usage"))
            report["usage"] = {**ledger, "items": [row for row in ledger["items"] if row["job_id"] in verified_ids]}
            report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"Budget upper bound: CNY {ledger['total_upper_yuan']:.6f}", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--base-url", default="http://127.0.0.1:8080")
    cli.add_argument("--output", type=Path, default=Path("data/acceptance"))
    cli.add_argument("--resume", action="store_true", help="Reuse successful jobs on the same deployment")
    args = cli.parse_args()
    run(args.output, args.base_url, args.resume)

