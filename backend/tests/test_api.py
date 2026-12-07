from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.auth import issue_session
from app.config import get_settings
from app.database import Base, get_db
from app.models import MediaAsset, Project, User


@pytest.fixture
def api_context(monkeypatch) -> Generator[tuple[TestClient, str, str, str, str], None, None]:
    monkeypatch.setenv("JWT_SECRET", "a-long-test-secret-for-jwt-signing-0123456789")
    get_settings.cache_clear()
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    def override_db():
        with TestingSession() as session:
            yield session

    main.app.dependency_overrides[get_db] = override_db
    with TestingSession() as db:
        owner = User(telegram_id=101, first_name="Owner")
        outsider = User(telegram_id=202, first_name="Outsider")
        db.add_all([owner, outsider])
        db.commit()
        db.refresh(owner)
        db.refresh(outsider)
        owner_token, outsider_token = issue_session(owner), issue_session(outsider)
        project = Project(user_id=owner.id, title="Owned project")
        db.add(project)
        db.commit()
        db.refresh(project)
        asset = MediaAsset(project_id=project.id, object_key=f"users/{owner.id}/source.mp4", original_name="source.mp4", content_type="video/mp4", size_bytes=100, duration_seconds=30, width=1280, height=720, has_audio=True)
        db.add(asset)
        db.commit()
        db.refresh(asset)
        project_id, asset_id = project.id, asset.id
    with TestClient(main.app) as client:
        yield client, owner_token, outsider_token, project_id, asset_id
    main.app.dependency_overrides.clear()
    get_settings.cache_clear()
    Base.metadata.drop_all(engine)
    engine.dispose()


def test_project_requires_authenticated_owner(api_context):
    client, owner_token, outsider_token, project_id, _ = api_context
    assert client.get("/api/v1/projects").status_code == 401
    response = client.get(f"/api/v1/projects/{project_id}", headers={"Authorization": f"Bearer {owner_token}"})
    assert response.status_code == 200
    forbidden = client.get(f"/api/v1/projects/{project_id}", headers={"Authorization": f"Bearer {outsider_token}"})
    assert forbidden.status_code == 404


def test_job_creation_checks_asset_ownership(api_context, monkeypatch):
    client, owner_token, outsider_token, _, asset_id = api_context
    monkeypatch.setattr(main.process_video, "delay", lambda job_id: None)
    good = client.post(f"/api/v1/assets/{asset_id}/jobs", json={"targets": ["long", "shorts"], "style": "clean"}, headers={"Authorization": f"Bearer {owner_token}"})
    assert good.status_code == 202
    assert good.json()["status"] == "queued"
    second = client.post(f"/api/v1/assets/{asset_id}/jobs", json={"targets": ["long"]}, headers={"Authorization": f"Bearer {owner_token}"})
    assert second.status_code == 202
    limited = client.post(f"/api/v1/assets/{asset_id}/jobs", json={"targets": ["shorts"]}, headers={"Authorization": f"Bearer {owner_token}"})
    assert limited.status_code == 429
    denied = client.post(f"/api/v1/assets/{asset_id}/jobs", json={"targets": ["long"]}, headers={"Authorization": f"Bearer {outsider_token}"})
    assert denied.status_code == 404


def test_local_upload_validates_and_removes_invalid_video(api_context, monkeypatch):
    from pathlib import Path

    from app.config import get_settings

    client, owner_token, _, project_id, _ = api_context
    storage_root = Path(__file__).resolve().parents[2] / "work" / "test-local-storage"
    storage_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("STORAGE_ROOT", str(storage_root))
    get_settings.cache_clear()
    headers = {"Authorization": f"Bearer {owner_token}"}
    started = client.post(f"/api/v1/projects/{project_id}/uploads", json={"filename": "bad.mp4", "content_type": "video/mp4", "size_bytes": 10}, headers=headers)
    assert started.status_code == 200
    upload_id = started.json()["upload_id"]
    uploaded = client.put(
        f"/api/v1/uploads/{upload_id}",
        content=b"bad-video!",
        headers={**headers, "Content-Type": "video/mp4", "Content-Length": "10"},
    )
    assert uploaded.status_code == 204
    rejected = client.post(f"/api/v1/uploads/{upload_id}/complete", headers=headers)
    assert rejected.status_code == 422
    assert not [path for path in storage_root.rglob("*") if path.is_file()]
    get_settings.cache_clear()
