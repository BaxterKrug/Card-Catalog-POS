from fastapi import APIRouter, Depends, HTTPException, status
import subprocess
import sys
from threading import Lock
from pathlib import Path

from ..auth import get_current_user
from ..models import User, UserRole

router = APIRouter(prefix="/admin", tags=["admin"])
_closeout_lock = Lock()
_closeout_process = None


@router.post("/close-out", status_code=status.HTTP_202_ACCEPTED)
def close_out(current_user: User = Depends(get_current_user)):
    global _closeout_process

    if current_user.role not in {UserRole.OWNER, UserRole.MANAGER, UserRole.EMPLOYEE}:
        raise HTTPException(status_code=403, detail="Only staff can close out.")
    if sys.platform != "win32":
        raise HTTPException(status_code=503, detail="Close out is only available on Windows.")

    repo_root = Path(__file__).resolve().parents[2]
    script = repo_root / "scripts" / "daily_shutdown_and_git_push.ps1"
    if not script.is_file():
        raise HTTPException(status_code=503, detail="Close-out script not found.")

    with _closeout_lock:
        if _closeout_process is not None and _closeout_process.poll() is None:
            raise HTTPException(status_code=409, detail="Close out is already in progress.")
        try:
            _closeout_process = subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-StartDelaySeconds", "3"],
                cwd=str(repo_root),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
            )
        except OSError as exc:
            raise HTTPException(status_code=503, detail="Could not start close out.") from exc

    return {"status": "started"}


@router.post("/run-tests")
def run_tests():
    """Run the project's test suite (pytest) and return stdout/stderr.

    Intended for local/dev use only.
    """
    repo_root = Path(__file__).resolve().parents[2]
    try:
        # Run pytest in the repository root
        result = subprocess.run(
            ["pytest", "-q"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=120,
        )
    except subprocess.TimeoutExpired as exc:
        return {"status": "timeout", "output": str(exc)}

    # Truncate output to avoid huge payloads
    out = (result.stdout or "") + ("\n" + (result.stderr or "") if result.stderr else "")
    max_len = 20_000
    if len(out) > max_len:
        out = out[:max_len] + "\n...output truncated..."

    return {
        "returncode": result.returncode,
        "output": out,
    }
