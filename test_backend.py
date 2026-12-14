from fastapi.testclient import TestClient
import pytest

from backend import create_app


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "test.sqlite3")) as client:
        yield client


def save(client, day, quote):
    return client.post("/api/runs", json={"delivery_age": day, "quoted_days": quote})


def test_local_signup(client):
    assert client.post("/api/waitlist", json={"email": "missing-domain"}).status_code == 400
    for email in ("Test@example.invalid", "test@example.invalid"):
        assert client.post("/api/waitlist", json={"email": email}).json() == {"ok": True}
    assert client.get("/api/waitlist").status_code == 405


@pytest.mark.parametrize("day,quote,eligible,passed", [
    (15, 15, True, True), (16, 15, False, True),
    (21, 30, False, False), (0, 30, True, False),
])
def test_policy(client, day, quote, eligible, passed):
    response = save(client, day, quote)
    assert response.status_code == 201
    assert response.json()["eligible"] is eligible
    assert response.json()["passed"] is passed


def test_review(tmp_path):
    path = tmp_path / "runs.sqlite3"
    with TestClient(create_app(path)) as client:
        save(client, 21, 30)
        save(client, 12, 15)
        pending = client.get("/api/runs?pending=true").json()
        assert pending["summary"] == {"total": 2, "passed": 1, "pending": 1}
        assert [r["id"] for r in pending["runs"]] == [1]
        url = "/api/runs/1/review"
        assert client.post(url, json={"corrected_days": 20}).status_code == 422
        correction = {"corrected_days": 15}
        assert client.post(url, json=correction).status_code == 200
        assert client.post(url, json=correction).status_code == 409
        assert client.post("/api/runs/2/review", json=correction).status_code == 409
    with TestClient(create_app(path)) as client:
        run = client.get("/api/runs/1").json()
        assert run["quoted_days"] == 30 and run["corrected_days"] == 15
        assert run["status"] == "corrected" and not run["passed"]
        assert len(run["trace"]) == 5
        assert client.get("/api/runs?pending=true").json()["runs"] == []


def test_validation_and_routes(client):
    assert "Bloomtrace" in client.get("/").text
    assert client.get("/api/runs/42").status_code == 404
    assert client.get("/bloomtrace.sqlite3").status_code == 404
    for age, quote in [(-1, 15), (31, 15), (True, 30), (12, 0), ("1", 30)]:
        assert save(client, age, quote).status_code == 422
    assert client.get("/api/runs").json()["summary"]["total"] == 0


def audit(client, kind, **data):
    return client.post("/api/checks/" + kind, json={"revision": 1, **data})


def rule(client):
    assert audit(client, "rule", revision=0, days=14).status_code == 200


def test_batch_and_garden(client):
    rule(client)
    rows = audit(client, "batch", source="csv",
                 text="delivery_age,decision\n14,accept\n15,accept\n21,decline").json()["rows"]
    assert [row["status"] for row in rows] == ["match", "conflict", "match"]
    assert audit(client, "batch", source="garden", text="").status_code == 422
    save(client, 9, 14)
    assert audit(client, "batch", source="garden", text="").json()["rows"][0]["status"] == "match"


def test_documents(client):
    rule(client)
    rows = audit(client, "policy", text="Returns accepted within 14 days. Shipping takes 3 days.",
                 faq="We have a 30-day return window.").json()["rows"]
    assert [r["status"] for r in rows] == ["match", "conflict"]
    rows = audit(client, "policy", text="Returns within 7 days or 14 days.",
                 faq="Contact support.").json()["rows"]
    assert all(row["status"] == "review" for row in rows)


def test_campaign_export_and_revision(tmp_path):
    db = tmp_path / "rules.sqlite3"
    with TestClient(create_app(db)) as client:
        rule(client)
        report = audit(client, "campaign", text="campaign_id,return_days\nJuly,21\nAutumn,14").json()
        url = f"/api/checks/{report['id']}/csv"
        corrected = client.get(url + "?corrected=true").text
        assert "July,14" in corrected and "Autumn,14" in corrected
        assert "July,21,14,conflict" in client.get(url).text
    with TestClient(create_app(db)) as client:
        assert client.get("/api/checks").json()["latest"] == [report]
        assert audit(client, "campaign", text=corrected).json()["rows"][0]["status"] == "match"
        assert audit(client, "rule", days=25).status_code == 200
        assert client.get(url + "?corrected=true").status_code == 409
        assert audit(client, "rule", days=10).status_code == 409
        assert client.get("/api/checks").json()["latest"] == []


def test_bad_csv(client):
    rule(client)
    for body in ["", "delivery_age,decision\n3,maybe", "delivery_age,decision\n-1,accept"]:
        assert audit(client, "batch", text=body, source="csv").status_code == 422
    for body in ["x,10\nx,14", "=123,10", "a,999", "id,1,3"]:
        assert audit(client, "campaign", text="campaign_id,return_days\n"+body).status_code == 422
    assert client.get("/api/checks").json()["latest"] == []


@pytest.mark.parametrize("kind,total,matches", [
    ("batch", 40, 34), ("policy", 2, 1), ("campaign", 12, 8)
])
def test_sample_isolated(client, kind, total, matches):
    url = "/api/checks/samples/" + kind
    sample = client.get(url).json()
    assert sample["days"] == 15 and sample["inputs"]
    assert len(sample["rows"]) == total
    assert sum(r["status"] == "match" for r in sample["rows"]) == matches
    assert client.get("/api/checks").json()["rule"]["revision"] == 0
    rule(client)
    audit(client, "policy", text="14-day return window", faq="Returns within 30 days.")
    before = client.get("/api/checks").json()
    assert client.get(url).json() == sample
    assert len(client.get(url + "/csv").text.splitlines()) == total + 1
    if kind == "campaign":
        lines = client.get(url + "/csv?corrected=true").text.splitlines()
        assert len(lines) == 13 and all(line.endswith(",15") for line in lines[1:])
    assert client.get("/api/checks").json() == before
