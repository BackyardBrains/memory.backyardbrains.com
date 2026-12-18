"""Task owner, links and create/update timestamps against an in-memory SQL database.

Covers: owner normalization and the legacy "Owner:" description line, link
validation, warnings instead of rejections for a missing owner or project,
and that older callers (no owner, no links) keep working.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from db.schema import Project, Task
from services.memory_api.main import app, get_db_session, get_user_from_api_key


@pytest.fixture
def client(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine, tables=[Project.__table__, Task.__table__])
    with Session(engine) as session:
        session.add(Project(id=3, slug="website", title="Website"))
        session.commit()
        monkeypatch.setitem(app.dependency_overrides, get_db_session, lambda: session)
        monkeypatch.setitem(app.dependency_overrides, get_user_from_api_key, lambda: "owner-test")
        yield TestClient(app)
    engine.dispose()


def create(client, **body):
    response = client.post("/v1/tasks", json={"description": "Fix robots.txt", **body})
    assert response.status_code == 200, response.text
    return response.json()


def test_legacy_post_still_works_and_warns_about_missing_owner_and_project(client):
    out = create(client)
    assert out["id"] and out["owner"] is None and out["links"] is None
    assert out["created_at"] and out["updated_at"]
    assert len(out["warnings"]) == 2
    assert any(w.startswith("owner missing") for w in out["warnings"])
    assert any(w.startswith("project missing") for w in out["warnings"])


def test_full_post_has_no_warnings_and_round_trips_through_get_and_list(client):
    links = [{"label": "robots.txt", "url": "https://backyardbrains.com/robots.txt"},
             {"label": "PR", "url": "http://github.com/BackyardBrains/site/pull/1"}]
    out = create(client, owner="server-claude", project_slug="website", links=links)
    assert out["warnings"] == []
    assert out["project_id"] == 3 and out["owner"] == "server-claude"
    got = client.get(f"/v1/tasks/{out['id']}").json()
    assert got["owner"] == "server-claude" and got["links"] == links
    listed = client.get("/v1/tasks").json()[0]
    assert listed["owner"] == "server-claude" and listed["links"] == links and listed["partOf"] == "byb:project/website"


@pytest.mark.parametrize("owner", ["greg", " Greg ", "GAGEGREG", "Greg  Gage", "greg@backyardbrains.com"])
def test_greg_aliases_normalize_to_greg(client, owner):
    assert create(client, owner=owner)["owner"] == "greg"


def test_other_owners_are_stripped_but_keep_their_case(client):
    assert create(client, owner="  Marija ")["owner"] == "Marija"


@pytest.mark.parametrize(
    ("description", "owner"),
    [
        ("Fix robots.txt\nOwner: server-claude", "server-claude"),
        ("[project: book] Owner: Greg Gage. Read the chapter.", "greg"),
        ("Check the release\nOwner: greg (with Stan). Keep the context.", "greg"),
        ("Owner: Marija; ask Greg about the reply.", "Marija"),
        ("Left, for server-claude: fix robots.txt", None),
    ],
)
def test_owner_comes_from_the_description_line_when_not_sent(client, description, owner):
    assert create(client, description=description)["owner"] == owner


def test_explicit_owner_wins_over_description_line(client):
    assert create(client, description="Do it\nOwner: Marija", owner="codex")["owner"] == "codex"


def test_unknown_project_slug_warns_instead_of_failing(client):
    out = create(client, owner="greg", project_slug="nope")
    assert out["project_id"] is None
    assert any("'nope' not found" in w for w in out["warnings"])


@pytest.mark.parametrize("description", ["", "   ", "\n"])
def test_blank_description_is_rejected(client, description):
    assert client.post("/v1/tasks", json={"description": description}).status_code == 422


@pytest.mark.parametrize(
    "links",
    [
        [{"label": "x", "url": "ftp://example.com/file"}],
        [{"label": "x", "url": "javascript:alert(1)"}],
        [{"label": "x", "url": "/relative/path"}],
        [{"label": "x", "url": "https://"}],
        [{"label": "", "url": "https://example.com"}],
        [{"label": "y" * 81, "url": "https://example.com"}],
        [{"url": "https://example.com"}],
        [{"label": f"l{i}", "url": f"https://example.com/{i}"} for i in range(11)],
    ],
)
def test_invalid_links_are_rejected_on_post_and_patch(client, links):
    assert client.post("/v1/tasks", json={"description": "x", "links": links}).status_code == 422
    task_id = create(client)["id"]
    assert client.patch(f"/v1/tasks/{task_id}", json={"links": links}).status_code == 422
    assert client.get(f"/v1/tasks/{task_id}").json()["links"] is None


def test_ten_links_with_80_character_labels_are_accepted(client):
    links = [{"label": "a" * 80, "url": f"https://example.com/{i}"} for i in range(10)]
    assert create(client, links=links)["links"] == links


def test_patch_sets_owner_and_links_clears_them_and_bumps_updated_at(client):
    out = create(client)
    task_id = out["id"]
    links = [{"label": "Doc", "url": "https://docs.google.com/document/d/1"}]
    patched = client.patch(f"/v1/tasks/{task_id}", json={"owner": "Greg Gage", "links": links}).json()
    assert patched["owner"] == "greg" and patched["links"] == links
    assert patched["updated_at"] >= out["updated_at"] and patched["created_at"] == out["created_at"]
    untouched = client.patch(f"/v1/tasks/{task_id}", json={"status": "In Progress"}).json()
    assert untouched["owner"] == "greg" and untouched["links"] == links
    cleared = client.patch(f"/v1/tasks/{task_id}", json={"owner": "", "links": None}).json()
    assert cleared["owner"] is None and cleared["links"] is None


def test_explicit_owner_prose_is_cut():
    from services.memory_api.main import _normalize_task_owner
    assert _normalize_task_owner("Greg (review)") == "greg"
    assert _normalize_task_owner("server-claude. waiting on Greg") == "server-claude"
