"""Task list pagination against an isolated in-memory SQL database."""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from db.schema import Project, Task
from services.memory_api.main import app, get_db_session, get_user_from_api_key


@pytest.fixture
def task_client(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine, tables=[Project.__table__, Task.__table__])
    with Session(engine) as session:
        monkeypatch.setitem(app.dependency_overrides, get_db_session, lambda: session)
        monkeypatch.setitem(app.dependency_overrides, get_user_from_api_key, lambda: "pagination-test")
        yield TestClient(app), session
    engine.dispose()


def add_tasks(session, count):
    session.add_all(Task(id=task_id, description=f"Task {task_id}", status="To Do") for task_id in range(1, count + 1))
    session.commit()


def page(client, **params):
    response = client.get("/v1/tasks", params=params)
    assert response.status_code == 200, response.text
    assert isinstance(response.json(), list)
    return response.json()


def test_no_cursor_preserves_default_order_limit_and_response(task_client):
    client, session = task_client
    add_tasks(session, 250)

    rows = page(client)

    assert [row["id"] for row in rows] == list(range(250, 200, -1))
    assert rows[0]["@id"] == "byb:task/250"
    assert rows[0]["partOf"] is None
    assert rows[0]["dueDate"] is None
    assert len(page(client, limit=999)) == 200


@pytest.mark.parametrize("count, page_sizes", [(450, [200, 200, 50, 0]), (400, [200, 200, 0])])
def test_walks_every_task_once_including_older_unprojected_rows(task_client, count, page_sizes):
    client, session = task_client
    add_tasks(session, count)
    params = {"include_complete": "false", "limit": 200}
    ids = []
    sizes = []
    while True:
        rows = page(client, **params)
        sizes.append(len(rows))
        if not rows:
            break
        ids.extend(row["id"] for row in rows)
        params["before_id"] = min(row["id"] for row in rows)

    assert sizes == page_sizes
    assert ids == list(range(count, 0, -1))
    assert len(set(ids)) == count


@pytest.mark.parametrize("change", ["insert", "delete"])
def test_changes_between_pages_do_not_shift_the_cursor(task_client, change):
    client, session = task_client
    add_tasks(session, 6)
    first = page(client, limit=3)
    if change == "insert":
        session.add(Task(id=7, description="Inserted after first page", status="To Do"))
    else:
        session.exec(delete(Task).where(Task.id == 5))
    session.commit()

    second = page(client, limit=3, before_id=first[-1]["id"])

    assert [row["id"] for row in first] == [6, 5, 4]
    assert [row["id"] for row in second] == [3, 2, 1]
    assert page(client, before_id=1) == []
    assert page(client, limit=1)[0]["id"] == (7 if change == "insert" else 6)


def test_cursor_preserves_project_status_attention_and_draft_fields(task_client):
    client, session = task_client
    session.add_all([
        Project(id=1, slug="first", title="First"),
        Project(id=2, slug="other", title="Other"),
    ])
    session.commit()
    session.add_all([
        Task(id=9, description="Beyond cursor", status="In Progress", project_id=1),
        Task(id=8, description="Other project", status="In Progress", project_id=2),
        Task(id=7, description="Terminal", status="In Progress — Complete", project_id=1),
        Task(id=6, description="Deferred", status="In Progress", project_id=1, attention_state="deferred"),
        Task(id=5, description="Future snooze", status="In Progress", project_id=1,
             attention_state="snoozed", snooze_until=datetime(2099, 1, 1)),
        Task(id=4, description="Different status", status="To Do", project_id=1),
        Task(id=3, description="Read the full draft\nSupporting detail.", status="In Progress", project_id=1,
             draft_text="Draft body stays intact.", state="ready", due_date=datetime(2026, 12, 20)),
        Task(id=2, description="Elapsed snooze", status="In Progress", project_id=1,
             attention_state="snoozed", snooze_until=datetime(2020, 1, 1)),
    ])
    session.commit()
    params = dict(before_id=9, limit=1, project_slug="first", status="progress",
                  include_complete="false", today_eligible="true")

    first = page(client, **params)
    second = page(client, **{**params, "before_id": first[0]["id"]})

    assert [row["id"] for row in first + second] == [3, 2]
    assert first[0]["description"] == "Read the full draft\nSupporting detail."
    assert first[0]["draft_text"] == "Draft body stays intact."
    assert first[0]["state"] == "ready"
    assert first[0]["partOf"] == "byb:project/first"
    assert first[0]["dueDate"] == "2026-12-20T00:00:00"


@pytest.mark.parametrize("cursor", [0, -1, "invalid"])
def test_rejects_invalid_cursor(task_client, cursor):
    client, _ = task_client

    response = client.get("/v1/tasks", params={"before_id": cursor})

    assert response.status_code == 422
