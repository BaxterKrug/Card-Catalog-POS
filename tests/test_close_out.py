from unittest.mock import Mock
from types import SimpleNamespace
import sys

import pytest
from fastapi.testclient import TestClient

from checkoutdesignator.app.main import app
from checkoutdesignator.auth import get_current_user
from checkoutdesignator.models import User, UserRole
from checkoutdesignator.routers import admin


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(admin, "_closeout_process", None)
    monkeypatch.setattr(admin, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(admin.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(admin.subprocess, "CREATE_NEW_PROCESS_GROUP", 512, raising=False)
    test_client = TestClient(app)
    try:
        yield test_client
    finally:
        test_client.close()
        app.dependency_overrides.clear()


def as_user(role):
    app.dependency_overrides[get_current_user] = lambda: User(username="test", name="Test", role=role)


def test_close_out_requires_authentication(client, monkeypatch):
    launch = Mock()
    monkeypatch.setattr(admin.subprocess, "Popen", launch)
    assert client.post("/api/admin/close-out").status_code in (401, 403)
    launch.assert_not_called()


@pytest.mark.parametrize("role", [UserRole.OWNER, UserRole.MANAGER, UserRole.EMPLOYEE])
def test_close_out_starts_once(client, monkeypatch, role):
    as_user(role)
    process = Mock()
    process.poll.return_value = None
    launch = Mock(return_value=process)
    monkeypatch.setattr(admin.subprocess, "Popen", launch)
    response = client.post("/api/admin/close-out")
    assert response.status_code == 202
    assert response.json() == {"status": "started"}
    command = launch.call_args.args[0]
    assert command[-2:] == ["-StartDelaySeconds", "3"]
    assert command[-3].endswith("daily_shutdown_and_git_push.ps1")
    assert client.post("/api/admin/close-out").status_code == 409
    launch.assert_called_once()


def test_close_out_reports_launch_failure(client, monkeypatch):
    as_user(UserRole.OWNER)
    monkeypatch.setattr(admin.subprocess, "Popen", Mock(side_effect=OSError("failed")))
    assert client.post("/api/admin/close-out").status_code == 503


@pytest.mark.skipif(sys.platform != "win32", reason="Requires Windows PowerShell")
def test_close_out_executes_script(client, monkeypatch, tmp_path):
    as_user(UserRole.OWNER)
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    marker = tmp_path / "started.txt"
    script = scripts / "daily_shutdown_and_git_push.ps1"
    marker_path = str(marker).replace("'", "''")
    script.write_text(
        f"param([int]$StartDelaySeconds)\nSet-Content -LiteralPath '{marker_path}' -Value 'started'\n",
        encoding="utf-8",
    )
    root = SimpleNamespace(parents=[None, None, tmp_path])
    monkeypatch.setattr(admin, "Path", Mock(return_value=SimpleNamespace(resolve=lambda: root)))

    assert client.post("/api/admin/close-out").status_code == 202
    assert admin._closeout_process.wait(timeout=15) == 0
    assert marker.is_file(), "PowerShell exited without executing the script"
    assert marker.read_text().strip() == "started"