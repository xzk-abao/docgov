"""机器级 Agent 钩子脚本副本的检查与安装。

全局钩子配置（Claude Code / Codex）引用的是项目外固定路径的脚本副本，
不在项目托管清单的覆盖范围内；这里按模板哈希核对副本，并在需要时重写。
只读配置文件，不修改其中的 JSON 配置。
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from .manifest import repo_root, sha256_file

TEMPLATE_REL = Path("templates") / "agent" / "docgov-on-edit.js"
SCRIPT_NAME = "docgov-on-edit.js"
COMMAND_PATH = re.compile(r"""([^\s"']*docgov-on-edit\.js)""")
STATUS_LABELS = {
    "ok": "[OK]",
    "skipped": "[SKIP]",
    "missing-entry": "[FAIL]",
    "missing-script": "[FAIL]",
    "drift": "[FAIL]",
    "invalid": "[FAIL]",
}


@dataclass
class ConfigSpec:
    label: str
    path: Path


@dataclass
class CheckItem:
    label: str
    config: Path
    script: Path | None
    status: str
    message: str


@dataclass
class InstallItem:
    script: Path
    status: str  # written | unchanged
    backup: Path | None
    message: str


@dataclass
class RegisterItem:
    label: str
    config: Path
    status: str  # updated | unchanged | skipped
    backup: Path | None
    message: str


ENTRY_MATCHER = "Write|Edit|MultiEdit|NotebookEdit|apply_patch"
ENTRY_TIMEOUT = 30


def template_path(template: Path | None = None) -> Path:
    return Path(template) if template else repo_root() / TEMPLATE_REL


def default_configs(
    claude_settings: Path | str | None = None,
    codex_hooks: Path | str | None = None,
    home: Path | str | None = None,
    dsh_hooks: Path | str | None = None,
) -> list[ConfigSpec]:
    base = Path(home) if home else Path.home()
    specs = [
        ConfigSpec(
            "Claude Code",
            Path(claude_settings) if claude_settings else base / ".claude" / "settings.json",
        ),
        ConfigSpec(
            "Codex",
            Path(codex_hooks) if codex_hooks else base / ".codex" / "hooks.json",
        ),
    ]
    if dsh_hooks:
        specs.append(ConfigSpec("DSH", Path(dsh_hooks)))
    return specs


def registered_scripts(data: object, config_path: Path) -> list[Path]:
    """从配置的 PostToolUse 钩子命令里提取引用的 docgov-on-edit.js 路径。"""
    if not isinstance(data, dict):
        return []
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return []
    groups = hooks.get("PostToolUse")
    if not isinstance(groups, list):
        return []
    found: list[Path] = []
    for group in groups:
        if not isinstance(group, dict):
            continue
        entries = group.get("hooks")
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            command = entry.get("command")
            if not isinstance(command, str):
                continue
            match = COMMAND_PATH.search(command)
            if not match:
                continue
            raw = match.group(1).strip("\"'")
            path = Path(raw)
            if not path.is_absolute():
                path = (config_path.parent / path).resolve()
            if path not in found:
                found.append(path)
    return found


def check_hook(
    *,
    claude_settings: Path | str | None = None,
    codex_hooks: Path | str | None = None,
    dsh_hooks: Path | str | None = None,
    template: Path | str | None = None,
    home: Path | str | None = None,
) -> tuple[list[CheckItem], list[str]]:
    template_path_ = template_path(template)
    if not template_path_.is_file():
        return [], [f"模板不存在：{template_path_}"]
    expected = sha256_file(template_path_)
    items: list[CheckItem] = []
    for spec in default_configs(claude_settings, codex_hooks, home, dsh_hooks):
        if not spec.path.is_file():
            items.append(CheckItem(spec.label, spec.path, None, "skipped", "配置文件不存在，跳过"))
            continue
        try:
            data = json.loads(spec.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            items.append(CheckItem(spec.label, spec.path, None, "invalid", f"配置无法解析：{error}"))
            continue
        scripts = registered_scripts(data, spec.path)
        if not scripts:
            items.append(
                CheckItem(
                    spec.label,
                    spec.path,
                    None,
                    "missing-entry",
                    "PostToolUse 未注册 docgov-on-edit.js",
                )
            )
            continue
        for script in scripts:
            if not script.is_file():
                items.append(
                    CheckItem(
                        spec.label,
                        spec.path,
                        script,
                        "missing-script",
                        f"未找到钩子脚本 {script}；运行 python docgov.py agent-hook install 修复",
                    )
                )
                continue
            actual = sha256_file(script)
            if actual != expected:
                items.append(
                    CheckItem(
                        spec.label,
                        spec.path,
                        script,
                        "drift",
                        f"脚本与模板不一致（{script}）；期望 sha256 {expected}，"
                        f"实际 {actual}；运行 python docgov.py agent-hook install 修复",
                    )
                )
            else:
                items.append(
                    CheckItem(
                        spec.label,
                        spec.path,
                        script,
                        "ok",
                        f"脚本与模板一致（{script}，sha256 {expected[:12]}…）",
                    )
                )
    return items, []


def _registered_dirs(configs: list[ConfigSpec]) -> tuple[list[Path], list[str]]:
    dirs: list[Path] = []
    warnings: list[str] = []
    for spec in configs:
        if not spec.path.is_file():
            continue
        try:
            data = json.loads(spec.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            warnings.append(f"{spec.label} 配置无法解析，跳过目录推断：{error}")
            continue
        for script in registered_scripts(data, spec.path):
            parent = script.parent
            if parent not in dirs:
                dirs.append(parent)
    return dirs, warnings


def _backup_path(script: Path) -> Path:
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    candidate = script.with_name(f"{script.name}.bak-{stamp}")
    counter = 1
    while candidate.exists():
        candidate = script.with_name(f"{script.name}.bak-{stamp}-{counter}")
        counter += 1
    return candidate


def install_hook(
    *,
    target_dir: Path | str | None = None,
    claude_settings: Path | str | None = None,
    codex_hooks: Path | str | None = None,
    dsh_hooks: Path | str | None = None,
    template: Path | str | None = None,
    home: Path | str | None = None,
) -> tuple[list[InstallItem], list[str]]:
    template_path_ = template_path(template)
    if not template_path_.is_file():
        return [], [f"模板不存在：{template_path_}"]
    configs = default_configs(claude_settings, codex_hooks, home, dsh_hooks)
    warnings: list[str] = []
    if target_dir:
        dirs = [Path(target_dir)]
    else:
        dirs, warnings = _registered_dirs(configs)
        if not dirs:
            base = Path(home) if home else Path.home()
            dirs = [base / ".claude" / "hooks"]
    desired = template_path_.read_bytes().replace(b"\r\n", b"\n")
    items: list[InstallItem] = []
    errors: list[str] = list(warnings)
    for directory in dirs:
        script = directory / SCRIPT_NAME
        try:
            if script.is_file() and script.read_bytes().replace(b"\r\n", b"\n") == desired:
                items.append(InstallItem(script, "unchanged", None, "已与模板一致"))
                continue
            directory.mkdir(parents=True, exist_ok=True)
            backup = None
            if script.is_file():
                backup = _backup_path(script)
                shutil.copy2(script, backup)
            script.write_bytes(desired)
            try:
                os.chmod(script, 0o755)
            except OSError:
                pass
        except OSError as error:
            errors.append(f"写入失败：{script}：{error}")
            continue
        message = "已写入模板副本"
        if backup:
            message += f"，旧内容备份为 {backup.name}"
        items.append(InstallItem(script, "written", backup, message))
    return items, errors


def _validate_config_shape(data: object) -> str | None:
    if not isinstance(data, dict):
        return "配置根节点不是 JSON 对象，结构不支持"
    hooks = data.get("hooks")
    if hooks is None:
        return None
    if not isinstance(hooks, dict):
        return "hooks 不是对象，结构不支持"
    post = hooks.get("PostToolUse")
    if post is not None and not isinstance(post, list):
        return "hooks.PostToolUse 不是列表，结构不支持"
    return None


def register_hook(
    script: Path | str,
    *,
    claude_settings: Path | str | None = None,
    codex_hooks: Path | str | None = None,
    dsh_hooks: Path | str | None = None,
    home: Path | str | None = None,
) -> tuple[list[RegisterItem], list[str]]:
    """在已有 Agent 配置的 PostToolUse 里追加一条 docgov-on-edit.js 登记。

    先校验全部配置再写入：任一配置解析或结构异常时一个文件都不改。
    """
    script = Path(script)
    command = f'node "{script}"'
    specs = default_configs(claude_settings, codex_hooks, home, dsh_hooks)
    items: list[RegisterItem] = []
    plans: list[tuple[ConfigSpec, dict, bytes]] = []
    errors: list[str] = []
    for spec in specs:
        if not spec.path.is_file():
            items.append(
                RegisterItem(spec.label, spec.path, "skipped", None, "配置文件不存在，跳过注册")
            )
            continue
        try:
            raw = spec.path.read_bytes()
            data = json.loads(raw.decode("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            errors.append(f"{spec.label} 配置无法解析：{spec.path}：{error}")
            continue
        shape_error = _validate_config_shape(data)
        if shape_error:
            errors.append(f"{spec.label} 配置{shape_error}：{spec.path}")
            continue
        existing = registered_scripts(data, spec.path)
        if existing:
            items.append(
                RegisterItem(
                    spec.label,
                    spec.path,
                    "unchanged",
                    None,
                    f"已注册（{existing[0]}），未改动",
                )
            )
            continue
        plans.append((spec, data, raw))
    if errors:
        return items, errors
    for spec, data, raw in plans:
        hooks = data.setdefault("hooks", {})
        if not isinstance(hooks, dict):
            errors.append(f"{spec.label} 配置 hooks 不是对象，结构不支持：{spec.path}")
            continue
        post = hooks.setdefault("PostToolUse", [])
        if not isinstance(post, list):
            errors.append(f"{spec.label} 配置 hooks.PostToolUse 不是列表，结构不支持：{spec.path}")
            continue
        post.append(
            {
                "matcher": ENTRY_MATCHER,
                "hooks": [
                    {"type": "command", "command": command, "timeout": ENTRY_TIMEOUT}
                ],
            }
        )
        backup = _backup_path(spec.path)
        try:
            shutil.copy2(spec.path, backup)
            text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
            spec.path.write_text(text, encoding="utf-8", newline="\n")
            readback = json.loads(spec.path.read_text(encoding="utf-8"))
            if not registered_scripts(readback, spec.path):
                raise ValueError("回读校验失败：未找到新增登记")
        except (OSError, ValueError, json.JSONDecodeError) as error:
            errors.append(f"{spec.label} 配置写入失败：{spec.path}：{error}")
            try:
                if backup.is_file():
                    shutil.copy2(backup, spec.path)
            except OSError:
                pass
            continue
        items.append(
            RegisterItem(
                spec.label,
                spec.path,
                "updated",
                backup,
                f"已在 PostToolUse 注册 {script}（旧配置备份为 {backup.name}）",
            )
        )
    return items, errors
