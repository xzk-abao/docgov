"""工作区检查：根目录登记、垃圾文件、符号链接越界、大文件、git 子仓状态。

项目根与子项目/子仓都不要求是 git 仓库；非 Git 子项目通过 scan_dirs 纳入一层扫描，
git 子仓自动纳入并额外检查未提交改动。只扫一层，不深入数据目录。
配置项（contract.yaml）：root_allow, root_entries, scan_dirs, data_dirs, ignore,
workspace_large_warn_mb, workspace_large_error_mb。
"""

from __future__ import annotations

import fnmatch
from pathlib import Path

from ..config import Contract
from ..paths import inside, read_text
from ..results import CheckOutcome, Diagnostic
from .contract import (
    STANDARD_ROOT,
    _is_junk_file,
    _root_entry_allowed,
    is_temp_name,
)


def _ignored(rel: str, name: str, patterns: list[str]) -> bool:
    return any(
        fnmatch.fnmatchcase(rel, p) or fnmatch.fnmatchcase(name, p)
        for p in patterns
        if p
    )


def _git_subdirs(path: Path) -> list[Path]:
    try:
        entries = list(path.iterdir())
    except OSError:
        return []
    return sorted(
        (
            entry
            for entry in entries
            if entry.is_dir()
            and not entry.is_symlink()
            and (entry / ".git").exists()
        ),
        key=lambda item: item.name.lower(),
    )


def _git_status_count(repo: Path) -> int | None:
    import subprocess

    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return sum(1 for line in proc.stdout.splitlines() if line.strip())


def run(root: Path, contract: Contract) -> CheckOutcome:
    root = Path(root).resolve()
    errors: list[str] = []
    warnings: list[str] = []
    if not root.is_dir():
        return CheckOutcome(
            check_id="workspace",
            exit_code=2,
            output=f"路径不是目录：{root}",
        )

    root_allow = contract.list_value("root_allow")
    root_entries = contract.list_value("root_entries")
    scan_dirs = contract.list_value("scan_dirs")
    data_dirs = contract.list_value("data_dirs")
    ignore = contract.list_value("ignore")
    allow = root_allow + root_entries
    warn_mb = contract.scalar("workspace_large_warn_mb", 1)
    error_mb = contract.scalar("workspace_large_error_mb", 5)

    readme = root / "README.md"
    readme_text = read_text(readme) if readme.is_file() else ""
    try:
        entries = sorted(root.iterdir(), key=lambda item: item.name.lower())
    except OSError as error:
        return CheckOutcome(
            check_id="workspace",
            exit_code=2,
            output=f"无法读取项目根：{error}",
        )

    scanned = len(entries)
    excluded = {name.lower() for name in data_dirs}

    # 1) 根目录登记与根级符号链接安全
    for entry in entries:
        if entry.is_symlink():
            if not inside(root, entry):
                errors.append(f"符号链接指向项目外：{entry.name}")
            elif not entry.exists():
                warnings.append(f"根目录存在失效符号链接：{entry.name}")
            continue
        if entry.is_file() and entry.name.lower().endswith(".md"):
            continue  # 根目录 Markdown 由契约检查管，避免重复告警
        if (
            entry.name.lower() in STANDARD_ROOT
            or _root_entry_allowed(entry.name, readme_text, allow)
        ):
            continue
        kind = "目录" if entry.is_dir() else "文件"
        suffix = "/" if entry.is_dir() else ""
        warnings.append(
            f"根目录存在未登记{kind}：{entry.name}{suffix}"
            "（在 README 目录地图或 contract.yaml 的 root_allow/root_entries 登记，或移走）"
        )

    # 2) 扫描范围：scan_dirs（含非 Git 子项目）+ git 子仓根层，排除 data_dirs，不跟随目录符号链接
    scan_roots: list[Path] = []
    for name in scan_dirs:
        candidate = root / name
        if candidate.is_symlink():
            if not inside(root, candidate):
                errors.append(f"符号链接指向项目外：{name}")
            continue
        if candidate.is_dir() and candidate.name.lower() not in excluded:
            scan_roots.append(candidate)
    for sub in _git_subdirs(root):
        if sub.name.lower() not in excluded and sub not in scan_roots:
            scan_roots.append(sub)

    for base in scan_roots:
        try:
            children = sorted(base.iterdir(), key=lambda item: item.name.lower())
        except OSError:
            continue
        for child in children:
            scanned += 1
            rel = child.relative_to(root).as_posix()
            if child.is_symlink():
                if not inside(root, child):
                    errors.append(f"符号链接指向项目外：{rel}")
                continue
            if not child.is_file():
                continue
            if not _ignored(rel, child.name, ignore) and _is_junk_file(child.name):
                warnings.append(f"疑似临时/日志文件：{rel}（确认无引用后清理）")
            if not _ignored(rel, child.name, ignore):
                try:
                    size = child.stat().st_size
                except OSError:
                    continue
                if error_mb > 0 and size > error_mb * 1024 * 1024:
                    errors.append(f"大文件（{size / 1024 / 1024:.1f} MB）：{rel}")
                elif warn_mb > 0 and size > warn_mb * 1024 * 1024:
                    warnings.append(
                        f"大文件（{size / 1024 / 1024:.1f} MB，待确认）：{rel}"
                    )

    # 3) 根目录文件：垃圾文件、大文件
    for entry in entries:
        if not entry.is_file() or entry.is_symlink():
            continue
        if entry.name.lower() in excluded:
            continue
        if not _ignored(entry.name, entry.name, ignore) and _is_junk_file(entry.name):
            warnings.append(f"疑似临时/日志文件：{entry.name}（确认无引用后清理）")
        if entry.name.lower().endswith(".md") or is_temp_name(entry.name):
            continue
        if _ignored(entry.name, entry.name, ignore):
            continue
        try:
            size = entry.stat().st_size
        except OSError:
            continue
        if error_mb > 0 and size > error_mb * 1024 * 1024:
            errors.append(f"大文件（{size / 1024 / 1024:.1f} MB）：{entry.name}")
        elif warn_mb > 0 and size > warn_mb * 1024 * 1024:
            warnings.append(
                f"大文件（{size / 1024 / 1024:.1f} MB，待确认）：{entry.name}"
            )

    # 4) 子仓工作区状态
    for sub in _git_subdirs(root):
        if sub.name.lower() in excluded:
            continue
        count = _git_status_count(sub)
        if count:
            warnings.append(f"git 子仓 {sub.name} 有 {count} 项未提交/未跟踪改动")

    diagnostics = [Diagnostic("error", item, code="WORKSPACE") for item in errors]
    diagnostics += [Diagnostic("warning", item, code="WORKSPACE") for item in warnings]
    return CheckOutcome(
        check_id="workspace",
        exit_code=1 if errors else 0,
        diagnostics=diagnostics,
        stats={"entries_scanned": scanned},
    )