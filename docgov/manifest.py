"""托管清单：版本、上游提交、文件哈希与权限；同步检查与健康诊断。"""

from __future__ import annotations

import datetime as dt
import difflib
import hashlib
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import TOOL_NAME, __version__
from .config import parse_contract
from .gitutil import git_output

MANIFEST_REL = "scripts/.docgov.json"
MANIFEST_SCHEMA = 2
PACKAGE_FILES = (
    "__init__.py",
    "config.py",
    "gitutil.py",
    "hook.py",
    "paths.py",
    "results.py",
    "runner.py",
    "checks/__init__.py",
    "checks/contract.py",
    "checks/workspace.py",
    "checks/freshness.py",
    "checks/links.py",
)
EXECUTABLE_FILES = {
    "scripts/doc_health.py",
    "scripts/docgov_hook.py",
    "scripts/check_contract.py",
    "scripts/git-hooks/pre-commit",
}
REPO_ROOT = Path(__file__).resolve().parent.parent


def package_dir() -> Path:
    return Path(__file__).resolve().parent


def repo_root() -> Path:
    """运行时工具仓根：package 的上一级（docgov.py 所在目录）。"""
    return package_dir().parent


def managed_sources(repo: Path | None = None) -> dict[str, Path]:
    base = Path(repo) if repo else repo_root()
    mapping: dict[str, Path] = {}
    pkg = base / "docgov"
    for name in PACKAGE_FILES:
        mapping[f"scripts/docgov/{name}"] = pkg / name
    mapping["scripts/doc_health.py"] = base / "templates" / "project" / "doc_health.py"
    mapping["scripts/docgov_hook.py"] = base / "templates" / "project" / "docgov_hook.py"
    mapping["scripts/check_contract.py"] = base / "templates" / "project" / "check_contract.py"
    mapping["scripts/git-hooks/pre-commit"] = (
        base / "templates" / "project" / "git-hooks" / "pre-commit"
    )
    return mapping


def sha256_bytes(data: bytes) -> str:
    """内容哈希；忽略 CRLF/LF 差异，避免跨平台检出误报漂移。"""
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def file_mode(rel: str) -> str:
    return "0755" if rel in EXECUTABLE_FILES else "0644"


def apply_mode(path: Path, rel: str) -> None:
    try:
        if rel in EXECUTABLE_FILES:
            os.chmod(path, 0o755)
        else:
            current = os.stat(path).st_mode & 0o777
            portable = current | 0o644
            try:
                os.chmod(path, portable & ~0o111 if rel not in EXECUTABLE_FILES else portable)
            except OSError:
                pass
    except OSError:
        pass


def upstream_commit(repo: Path | None = None) -> str:
    base = Path(repo) if repo else repo_root()
    top = git_output(base, "rev-parse", "--show-toplevel")
    if top:
        try:
            if os.path.normcase(str(Path(top).resolve())) == os.path.normcase(str(base.resolve())):
                commit = git_output(base, "rev-parse", "HEAD")
                if commit:
                    return commit
        except OSError:
            pass
    return "unversioned"


def upstream_dirty(repo: Path | None = None) -> bool:
    """工具仓是否处于未提交状态；清单记录提交哈希时需要标注。"""
    base = Path(repo) if repo else repo_root()
    top = git_output(base, "rev-parse", "--show-toplevel")
    if not top:
        return False
    try:
        if os.path.normcase(str(Path(top).resolve())) != os.path.normcase(str(base.resolve())):
            return False
    except OSError:
        return False
    status = git_output(base, "status", "--porcelain")
    return bool(status)


def build_manifest(repo: Path | None = None, today: dt.date | None = None) -> dict:
    today = today or dt.date.today()
    mapping = managed_sources(repo)
    files = {}
    for rel in sorted(mapping):
        source = mapping[rel]
        files[rel] = {"sha256": sha256_file(source), "mode": file_mode(rel)}
    return {
        "schema_version": MANIFEST_SCHEMA,
        "tool": TOOL_NAME,
        "version": __version__,
        "upstream_commit": upstream_commit(repo),
        "upstream_dirty": upstream_dirty(repo),
        "updated_at": today.isoformat(),
        "files": files,
    }


def manifest_path(target: Path) -> Path:
    return target / MANIFEST_REL


def load_manifest(target: Path) -> tuple[dict | None, str | None]:
    path = manifest_path(target)
    if not path.is_file():
        return None, f"缺少 {MANIFEST_REL}（先运行 docgov init）"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        return None, f"{MANIFEST_REL} 无法解析：{error}"
    if not isinstance(data, dict) or data.get("schema_version") != MANIFEST_SCHEMA:
        return None, (
            f"{MANIFEST_REL} 版本过旧或格式不支持：schema_version="
            f"{data.get('schema_version') if isinstance(data, dict) else '?'}"
            "（运行 docgov init --force 升级托管文件）"
        )
    if not isinstance(data.get("files"), dict):
        return None, f"{MANIFEST_REL} 缺少 files 清单"
    return data, None


@dataclass
class FilePlan:
    rel: str
    action: str  # unchanged | create | update | locally-modified | orphan
    old_hash: str | None
    desired_hash: str
    diff: str = ""


@dataclass
class SyncResult:
    target: Path
    plans: list[FilePlan] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    written: list[str] = field(default_factory=list)
    applied: bool = False

    @property
    def has_changes(self) -> bool:
        return any(item.action != "unchanged" for item in self.plans)

    @property
    def conflicts(self) -> list[FilePlan]:
        return [item for item in self.plans if item.action == "locally-modified"]

    @property
    def exit_code(self) -> int:
        if self.errors:
            return 2
        if self.conflicts:
            return 1
        if not self.applied and self.has_changes:
            return 1
        return 0


def _text_diff(rel: str, old: str | None, new: str) -> str:
    old_lines = (old or "").splitlines(keepends=True)
    new_lines = new.splitlines(keepends=True)
    chunks = list(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=f"a/{rel}" if old is not None else "/dev/null",
            tofile=f"b/{rel}",
            n=2,
        )
    )
    if len(chunks) > 80:
        chunks = chunks[:80] + ["…（diff 过长已截断）\n"]
    return "".join(chunks)


def plan_sync(
    target: Path, repo: Path | None = None, *, force: bool = False
) -> SyncResult:
    target = Path(target).resolve()
    result = SyncResult(target=target)
    if not target.is_dir():
        result.errors.append(f"项目根不存在或不是目录：{target}")
        return result
    manifest, error = load_manifest(target)
    if error or manifest is None:
        result.errors.append(error or "manifest 无法读取")
        return result
    mapping = managed_sources(repo)
    recorded_files = manifest.get("files", {})
    for rel, source in sorted(mapping.items()):
        desired = source.read_bytes().replace(b"\r\n", b"\n")
        desired_hash = sha256_bytes(desired)
        dest = target / rel
        actual_exists = dest.is_file()
        actual_hash = sha256_file(dest) if actual_exists else None
        recorded = recorded_files.get(rel)
        recorded_hash = recorded.get("sha256") if isinstance(recorded, dict) else None
        if actual_hash == desired_hash:
            action = "unchanged"
        elif actual_hash is None:
            action = "create"
        elif recorded_hash and actual_hash == recorded_hash:
            action = "update"
        else:
            action = "locally-modified"
        diff = ""
        if action != "unchanged":
            old_text = None
            if actual_exists:
                try:
                    old_text = dest.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    old_text = None
            diff = _text_diff(rel, old_text, desired.decode("utf-8"))
        result.plans.append(
            FilePlan(
                rel=rel,
                action=action,
                old_hash=actual_hash,
                desired_hash=desired_hash,
                diff=diff,
            )
        )
    result.plans.sort(key=lambda item: item.rel)
    # --force 只放宽“本地改动”冲突，不删除任何未托管文件
    if force:
        for item in result.plans:
            if item.action == "locally-modified":
                item.action = "update"
    return result


def apply_sync(result: SyncResult, repo: Path | None = None) -> SyncResult:
    if result.errors or result.conflicts:
        return result
    target = result.target
    mapping = managed_sources(repo)
    for item in result.plans:
        if item.action in {"create", "update"}:
            dest = target / item.rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            data = mapping[item.rel].read_bytes().replace(b"\r\n", b"\n")
            dest.write_bytes(data)
            apply_mode(dest, item.rel)
            result.written.append(item.rel)
        elif item.action == "unchanged":
            apply_mode(target / item.rel, item.rel)
    manifest = build_manifest(repo)
    path = target / MANIFEST_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    result.applied = True
    return result


def doctor(target: Path, repo: Path | None = None) -> tuple[list[str], list[str], dict]:
    """返回 (errors, warnings, info)。"""
    from .runner import _validate

    target = Path(target).resolve()
    errors: list[str] = []
    warnings: list[str] = []
    info: dict = {}
    if not target.is_dir():
        return [f"项目根不存在或不是目录：{target}"], warnings, info
    if sys.version_info < (3, 10):
        errors.append(
            f"Python 版本过低：{sys.version_info.major}.{sys.version_info.minor}（要求 >= 3.10）"
        )
    contract = parse_contract(target / "contract.yaml")
    errors.extend(_validate(contract, target))
    warnings.extend(contract.warnings)
    info["checks_registered"] = len(contract.checks)
    info["checks_enabled"] = len(contract.enabled_checks())
    info["checks"] = [
        f"{item.check_id}:{item.runtime}:{item.path}"
        + (f" — {item.description}" if item.description else "")
        for item in contract.checks
    ]

    manifest, error = load_manifest(target)
    if error:
        errors.append(error)
    if manifest:
        info["tool_version"] = manifest.get("version")
        info["upstream_commit"] = manifest.get("upstream_commit")
        info["upstream_dirty"] = bool(manifest.get("upstream_dirty"))
        recorded = manifest.get("files", {})
        mapping = managed_sources(repo)
        for rel in sorted(mapping):
            dest = target / rel
            if not dest.is_file():
                errors.append(f"托管文件缺失：{rel}")
                continue
            actual = sha256_file(dest)
            entry = recorded.get(rel)
            if not isinstance(entry, dict):
                errors.append(f"托管文件未记入清单：{rel}")
            elif entry.get("sha256") != actual:
                errors.append(
                    f"托管文件与清单不一致：{rel}（本地被改动或未同步；用 sync --check 查看）"
                )
        for rel, entry in sorted(recorded.items()):
            if rel not in mapping:
                warnings.append(f"清单包含当前工具不管理的文件：{rel}")
            elif isinstance(entry, dict) and entry.get("sha256") != sha256_file(mapping[rel]):
                warnings.append(
                    f"已安装版本落后于当前工具仓：{rel}（运行 sync 升级）"
                )
    return errors, warnings, info