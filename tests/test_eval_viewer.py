import pytest
from fastapi.testclient import TestClient

from evals import viewer


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(viewer, "RUNS", tmp_path)
    folder = tmp_path / "baseline"
    folder.mkdir()
    (folder / "cases.json").write_text('[{"id":"S01"}]')
    with TestClient(viewer.app, base_url="http://127.0.0.1") as client:
        yield client


def test_partial_run(client, tmp_path):
    (tmp_path / "generation").mkdir()
    assert client.get("/runs").json() == ["baseline"]
    data = client.get("/runs/baseline").json()
    assert data["cases"] == [{"id": "S01"}]
    assert data["captures"] == data["report"] == {}
    assert client.get("/runs/baseline/trace/S01").json() == {}
    assert client.get("/runs/missing").status_code == 404


def test_saved_results(client, tmp_path):
    folder = tmp_path / "baseline"
    (folder / "captures.jsonl").write_text('{"id":"S01","seconds":3}\n')
    (folder / "judgments.jsonl").write_text('{"id":"S01","pass":false}\n')
    (folder / "report.json").write_text('{"summary":{"total":1}}')
    (folder / "traces").mkdir()
    (folder / "traces/S01.json").write_text('{"turns":[]}')
    response = client.get("/runs/baseline")
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["captures"]["S01"]["seconds"] == 3
    assert data["judgments"]["S01"]["pass"] is False
    assert data["report"]["summary"]["total"] == 1
    assert client.get("/runs/baseline/trace/S01").json() == {"turns": []}


def test_read_only(client, tmp_path):
    path = tmp_path / "baseline/cases.json"
    original = path.read_bytes()
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert client.request(method, "/runs/baseline", json={}).status_code == 405
    assert path.read_bytes() == original
    assert client.get("/assets/__init__.py").status_code == 404
    assert client.get("/runs/baseline/trace/manifest").status_code == 404
    assert client.get("/runs", headers={"host": "example.org"}).status_code == 400
    (tmp_path / "baseline/review.json").symlink_to(path)
    assert client.get("/runs/baseline").status_code == 404


def test_invalid_artifact(client, tmp_path):
    (tmp_path / "baseline/captures.jsonl").write_text('{"id":')
    response = client.get("/runs/baseline")
    assert response.status_code == 422
    assert "captures.jsonl" in response.json()["detail"]
