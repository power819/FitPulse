"""E2E tests for the FitPulse REST API.

These tests exercise the full HTTP stack — FastAPI routing, request/response
validation, SQLAlchemy (SQLite in-memory) and the seeded demo data — through
Starlette's ``TestClient``.  They complete the Issue #10 (连向薇) testing
deliverable of 单元测试 + 集成测试 + E2E 测试, complementing:

* unit tests in ``backend/tests/`` (tools / orchestrator / router)
* the RAG integration test in ``tests/test_rag/``
* the contract-parity test in ``backend/tests/contracts/``
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models.database import Base, engine


@pytest.fixture()
def client():
    """A TestClient with a freshly seeded in-memory database for each test."""
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with TestClient(app) as test_client:
        yield test_client


# ---------------------------------------------------------------------------
# Liveness
# ---------------------------------------------------------------------------
def test_root(client):
    resp = client.get("/")
    assert resp.status_code == 200
    body = resp.json()
    assert body["service"] == "FitPulse API"
    assert body["version"]


def test_health(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


# ---------------------------------------------------------------------------
# User
# ---------------------------------------------------------------------------
def test_user_profile_roundtrip(client):
    resp = client.get("/api/v1/user/profile")
    assert resp.status_code == 200
    assert resp.json()["level"] == "beginner"
    assert resp.json()["weekly_days"] == 3

    updated = client.patch(
        "/api/v1/user/profile",
        json={"nickname": "FitPulse 测试用户", "goal": "build_muscle"},
    )
    assert updated.status_code == 200
    assert updated.json()["nickname"] == "FitPulse 测试用户"
    assert updated.json()["goal"] == "build_muscle"


def test_user_profile_validation(client):
    resp = client.patch("/api/v1/user/profile", json={"weekly_days": 99})
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# Exercise lookup
# ---------------------------------------------------------------------------
def test_exercises_search_by_keyword(client):
    resp = client.get("/api/v1/exercises/search", params={"q": "深蹲"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] >= 1
    assert any("深蹲" in item["name"] for item in body["exercises"])


def test_exercises_search_default(client):
    resp = client.get("/api/v1/exercises/search")
    assert resp.status_code == 200
    assert resp.json()["total"] >= 1  # demo catalog is seeded on startup


# ---------------------------------------------------------------------------
# Training plan
# ---------------------------------------------------------------------------
def test_plan_generate_and_fetch(client):
    resp = client.post(
        "/api/v1/plan/generate",
        json={"goal": "build_muscle", "level": "beginner", "weekly_days": 3},
    )
    assert resp.status_code == 200
    plan = resp.json()
    assert plan["status"] == "active"
    assert len(plan["days"]) == 3
    assert all(day["exercises"] for day in plan["days"])

    fetched = client.get(f"/api/v1/plan/{plan['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == plan["id"]
    assert len(fetched.json()["days"]) == 3


def test_plan_toggle_day_updates_stats(client):
    plan = client.post("/api/v1/plan/generate", json={"weekly_days": 3}).json()

    toggled = client.patch(f"/api/v1/plan/{plan['id']}/day/1/toggle")
    assert toggled.status_code == 200
    assert toggled.json()["is_completed"] is True

    stats = client.get("/api/v1/user/stats")
    assert stats.status_code == 200
    assert stats.json()["total_sessions"] == 1

    untoggled = client.patch(f"/api/v1/plan/{plan['id']}/day/1/toggle")
    assert untoggled.json()["is_completed"] is False


def test_plan_not_found(client):
    resp = client.get("/api/v1/plan/does-not-exist")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Posture correction
# ---------------------------------------------------------------------------
def test_correction_requires_file(client):
    resp = client.post("/api/v1/correction")
    assert resp.status_code == 400


def test_correction_upload_and_history(client):
    resp = client.post(
        "/api/v1/correction",
        files={"file": ("squat.png", b"\x89PNG\r\n\x1a\n" + b"0" * 64, "image/png")},
        data={"description": "深蹲时膝盖内扣", "exercise_name": "深蹲"},
    )
    assert resp.status_code == 200
    report = resp.json()
    assert report["photo_url"].startswith("/api/uploads/")
    assert report["overall_assessment"]

    history = client.get("/api/v1/correction/history")
    assert history.status_code == 200
    body = history.json()
    assert body["total"] == 1
    assert body["history"][0]["id"] == report["id"]


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------
def test_admin_exercise_crud(client):
    created = client.post(
        "/api/v1/admin/exercises",
        json={
            "name": "测试动作",
            "module": "standard_action",
            "difficulty": "beginner",
            "target_muscles": ["核心"],
        },
    )
    assert created.status_code == 201
    item = created.json()
    assert item["name"] == "测试动作"

    listing = client.get("/api/v1/admin/exercises", params={"search": "测试动作"})
    assert listing.status_code == 200
    assert listing.json()["total"] == 1
    assert listing.json()["exercises"][0]["id"] == item["id"]


def test_admin_users_and_dashboard(client):
    users = client.get("/api/v1/admin/users")
    assert users.status_code == 200
    assert users.json()["stats"]["total"] >= 1

    dashboard = client.get("/api/v1/admin/dashboard")
    assert dashboard.status_code == 200
    body = dashboard.json()
    assert body["total_users"] >= 1
    assert body["knowledge_entries"] >= 1


# ---------------------------------------------------------------------------
# Chat (SSE)
# ---------------------------------------------------------------------------
def test_chat_streams_sse_and_finishes(client):
    resp = client.post("/api/v1/chat", json={"message": "深蹲怎么做"})
    assert resp.status_code == 200
    assert "text/event-stream" in resp.headers["content-type"]

    body = resp.text
    assert '"session"' in body  # first event carries the session id
    assert '"done"' in body  # stream terminates with a done event
