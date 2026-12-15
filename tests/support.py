"""测试公共夹具。"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from docgov.cli import init_repo  # noqa: E402


def make_project(prefix: str = "docgov-test-"):
    tmp = tempfile.TemporaryDirectory(prefix=prefix)
    root = Path(tmp.name) / "proj"
    result = init_repo(root, install_hooks=False)
    assert result.exit_code == 0, result.errors
    return tmp, root


def run_health(root: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(root / "scripts" / "doc_health.py"), *extra],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )


def write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def append_check_contract(root: Path, text: str) -> None:
    path = root / "contract.yaml"
    path.write_text(path.read_text(encoding="utf-8") + text, encoding="utf-8")