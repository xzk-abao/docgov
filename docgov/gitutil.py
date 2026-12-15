"""git 子进程调用的唯一入口：失败返回 None，不向上抛异常。"""

from __future__ import annotations

import subprocess
from pathlib import Path


def git_output(repo: Path, *args: str, timeout: float | None = None) -> str | None:
    """执行 git 并返回去尾空白的 stdout；调用失败或非零退出返回 None。"""
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()
