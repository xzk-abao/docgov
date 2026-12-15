"""Agent 编辑钩子：把一次工具调用转换成一次防抖后的项目体检。

编辑类 PostToolUse 钩子可能被每次写入触发；按项目根做时间窗去重，避免
连续编辑时反复全量扫描。检查本身保持全量：链接和契约正确性是项目级的，
只查改动文件会漏掉被删除或改名的链接目标。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from .runner import format_report, run_all

DEFAULT_DEBOUNCE = 10.0
STATE_DIR_ENV = "DOCGOV_HOOK_STATE_DIR"
DEBOUNCE_ENV = "DOCGOV_HOOK_DEBOUNCE"
EDIT_TOOLS = {
    "write",
    "edit",
    "multiedit",
    "notebookedit",
    "apply_patch",
    "applypatch",
    "apply-patch",
}
PATCH_FILE = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$", re.M)
PATCH_MOVE = re.compile(r"^\*\*\* Move to: (.+)$", re.M)


@dataclass
class HookResult:
    root: Path | None
    exit_code: int = 0
    skipped: bool = False
    report: object | None = None
    error: str = ""


def _add_path(paths: list[str], value: object) -> None:
    if isinstance(value, str):
        text = value.strip()
        if text:
            paths.append(text)
        return
    if isinstance(value, list):
        for item in value:
            _add_path(paths, item)
        return
    if isinstance(value, dict):
        for key in ("file_path", "filePath", "path", "files"):
            if key in value:
                _add_path(paths, value[key])


def extract_changed_paths(payload: dict) -> list[str]:
    """从常见 agent 钩子负载里提取编辑目标；无法识别时返回空列表。"""
    paths: list[str] = []
    if isinstance(payload, dict):
        for key in ("file_path", "filePath", "path", "notebook_path", "files"):
            if key in payload:
                _add_path(paths, payload[key])
        for key in ("tool_input", "tool_response"):
            value = payload.get(key)
            if isinstance(value, dict):
                _add_path(paths, value)
                for key in ("patch", "input"):
                    patch = value.get(key)
                    if isinstance(patch, str):
                        paths.extend(match.strip() for match in PATCH_FILE.findall(patch))
                        paths.extend(match.strip() for match in PATCH_MOVE.findall(patch))

    seen: set[str] = set()
    result: list[str] = []
    for item in paths:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def find_project_root(start: Path) -> Path | None:
    """从当前位置向上找已安装 docgov 的项目根。"""
    try:
        current = Path(start).resolve()
    except OSError:
        return None
    for candidate in (current, *current.parents):
        scripts = candidate / "scripts"
        if (scripts / "docgov_hook.py").is_file() or (scripts / "doc_health.py").is_file():
            return candidate
    return None


def _payload_start(payload: dict) -> Path:
    for key in ("cwd", "project_dir", "root"):
        value = payload.get(key) if isinstance(payload, dict) else None
        if isinstance(value, str) and value.strip():
            return Path(value)
    env = os.environ.get("CLAUDE_PROJECT_DIR") or os.environ.get("DOCGOV_PROJECT_ROOT")
    return Path(env) if env else Path.cwd()


def _state_path(root: Path, state_dir: Path | None) -> Path:
    base = Path(state_dir) if state_dir else Path(tempfile.gettempdir()) / "docgov-hook"
    base.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()[:16]
    return base / f"{key}.json"


def _last_run(path: Path) -> float | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    value = data.get("last_run") if isinstance(data, dict) else None
    return float(value) if isinstance(value, (int, float)) else None


def _mark_run(path: Path, when: float, exit_code: int) -> None:
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        temp.write_text(
            json.dumps({"last_run": when, "exit_code": exit_code}, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(temp, path)
    except OSError:
        try:
            temp.unlink()
        except OSError:
            pass


def run_hook(
    root: Path | None,
    payload: dict | None = None,
    *,
    debounce: float = DEFAULT_DEBOUNCE,
    state_dir: Path | None = None,
    now: float | None = None,
    runner=run_all,
) -> HookResult:
    payload = payload or {}
    target = Path(root) if root else find_project_root(_payload_start(payload))
    if target is None:
        return HookResult(root=None, skipped=True)
    target = target.resolve()
    if not target.is_dir():
        return HookResult(root=target, exit_code=2, error=f"项目根不存在：{target}")

    when = time.time() if now is None else now
    try:
        state: Path | None = _state_path(target, state_dir)
    except OSError:
        state = None
    if debounce > 0 and state is not None:
        last = _last_run(state)
        if last is not None and when - last < debounce:
            return HookResult(root=target, skipped=True)

    try:
        report = runner(target)
    except Exception as error:  # 钩子失败不能静默，交给 agent 看见
        if state is not None:
            _mark_run(state, when, 2)
        return HookResult(
            root=target,
            exit_code=2,
            error=f"体检执行异常：{type(error).__name__}: {error}",
        )
    exit_code = 2 if report.exit_code else 0
    if state is not None:
        _mark_run(state, when, exit_code)
    return HookResult(root=target, exit_code=exit_code, report=report)


def _read_payload() -> dict:
    if sys.stdin.isatty():
        return {}
    try:
        raw = sys.stdin.read()
    except OSError:
        return {}
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _env_debounce() -> float:
    value = os.environ.get(DEBOUNCE_ENV, "")
    try:
        return float(value)
    except ValueError:
        return DEFAULT_DEBOUNCE


def _print_failure(result: HookResult, quiet: bool) -> None:
    if quiet:
        return
    text = result.error
    if not text and result.report is not None:
        text = format_report(result.report)
    if len(text) > 64 * 1024:
        text = text[: 64 * 1024] + "\n…（输出过长已截断）"
    print(f"[docgov] 自动体检未通过：{result.root}", file=sys.stderr)
    if text:
        print(text, file=sys.stderr)
    print(
        "先修复上述问题再继续；不要在未检查的情况下结束。"
        "（完整检查：python scripts/doc_health.py）",
        file=sys.stderr,
    )


def main(
    argv: list[str] | None = None,
    *,
    root: Path | None = None,
    debounce: float | None = None,
    force: bool = False,
    quiet: bool = False,
) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    if argv is not None:
        parser = argparse.ArgumentParser(description="agent 编辑钩子")
        parser.add_argument("--root", type=Path, default=None)
        parser.add_argument("--debounce", type=float, default=None)
        parser.add_argument("--full", action="store_true", help="跳过防抖，立即检查")
        parser.add_argument("--quiet", action="store_true", help="失败时不输出报告")
        parser.add_argument("--hook", action="store_true", help=argparse.SUPPRESS)
        args = parser.parse_args(argv)
        root = args.root or root
        debounce = args.debounce if args.debounce is not None else debounce
        force = force or args.full
        quiet = quiet or args.quiet

    payload = _read_payload()
    if root is None:
        root = find_project_root(_payload_start(payload))
    effective_debounce = 0.0 if force else (
        _env_debounce() if debounce is None else debounce
    )
    result = run_hook(root, payload, debounce=effective_debounce)
    if result.skipped:
        return 0
    if result.exit_code:
        _print_failure(result, quiet)
        return 2
    return 0
