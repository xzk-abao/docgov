"""contract.yaml 的零依赖解析。

只支持顶层标量/字符串列表，以及 checks: 下的映射列表；不实现完整 YAML。
复杂语义由项目专属检查器实现，不要塞进本解析器。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

LIST_KEYS = {
    "root_allow",
    "root_entries",
    "scan_dirs",
    "data_dirs",
    "ignore",
    "freshness_include",
    "freshness_exclude",
    "freshness_exclude_prefixes",
    "freshness_exclude_files",
    "link_include",
    "link_exclude",
    "scripts_index_exempt",
}
SCALAR_KEYS: dict[str, type] = {
    "freshness_days": int,
    "workspace_large_warn_mb": int,
    "workspace_large_error_mb": int,
    "link_anchors": bool,
    "link_wikilinks": str,
    "link_attachments_dir": str,
}
CHECK_FIELDS = {
    "id",
    "name",
    "description",
    "runtime",
    "path",
    "args",
    "timeout",
    "enabled",
}
RUNTIMES = {"builtin", "python", "node"}


@dataclass
class CheckSpec:
    check_id: str
    runtime: str
    path: str
    name: str = ""
    args: list[str] = field(default_factory=list)
    timeout: int = 120
    enabled: bool = True
    description: str = ""

    @property
    def label(self) -> str:
        return self.name or self.check_id


@dataclass
class Contract:
    path: Path
    values: dict[str, Any] = field(default_factory=dict)
    checks: list[CheckSpec] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    saw_checks_key: bool = False

    def list_value(self, key: str) -> list[str]:
        value = self.values.get(key, [])
        return list(value) if isinstance(value, list) else []

    def scalar(self, key: str, default: Any = None) -> Any:
        return self.values.get(key, default)

    def enabled_checks(self) -> list[CheckSpec]:
        return [item for item in self.checks if item.enabled]


def _strip_comment(line: str) -> str:
    return re.split(r"\s+#", line, maxsplit=1)[0].rstrip()


def _scalar_value(raw: str) -> Any:
    value = raw.strip().strip("\"'")
    lowered = value.lower()
    if lowered in {"true", "yes"}:
        return True
    if lowered in {"false", "no"}:
        return False
    if re.fullmatch(r"-?\d+", value):
        return int(value)
    return value


def _parse_inline_list(raw: str) -> list[str]:
    body = raw.strip()
    if not (body.startswith("[") and body.endswith("]")):
        return []
    return [
        item.strip().strip("\"'")
        for item in body[1:-1].split(",")
        if item.strip().strip("\"'")
    ]


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def parse_contract(path: Path) -> Contract:
    contract = Contract(path=path)
    if not path.is_file():
        return contract
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError as error:
        contract.errors.append(f"contract.yaml 无法读取：{error}")
        return contract

    current_list: str | None = None
    current: dict[str, Any] | None = None
    current_indent = 0
    pending_args_indent: int | None = None
    in_checks = False

    for lineno, original in enumerate(lines, 1):
        line = _strip_comment(original).rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indented = original[:1] in {" ", "\t"}

        if not indented:
            if current is not None:
                contract.checks.append(_make_check(current, contract))
                current = None
            current_list = None
            pending_args_indent = None
            in_checks = False
            match = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$", line)
            if not match:
                contract.errors.append(f"contract.yaml:{lineno}: 无法解析")
                continue
            key, raw = match.group(1), match.group(2).strip()
            if key == "checks":
                in_checks = True
                contract.saw_checks_key = True
                if raw:
                    contract.errors.append(
                        f"contract.yaml:{lineno}: checks 必须是缩进列表，不能写成行内值"
                    )
                continue
            if key in LIST_KEYS:
                if not raw:
                    contract.values[key] = []
                    current_list = key
                elif raw.startswith("["):
                    contract.values[key] = _parse_inline_list(raw)
                else:
                    contract.errors.append(f"contract.yaml:{lineno}: {key} 必须是列表")
                continue
            if key in SCALAR_KEYS:
                if not raw:
                    contract.errors.append(f"contract.yaml:{lineno}: {key} 缺少值")
                    continue
                value = _scalar_value(raw)
                expected = SCALAR_KEYS[key]
                if expected is int and (not isinstance(value, int) or isinstance(value, bool)):
                    contract.errors.append(f"contract.yaml:{lineno}: {key} 必须是整数")
                elif expected is bool and not isinstance(value, bool):
                    contract.errors.append(
                        f"contract.yaml:{lineno}: {key} 必须是 true/false"
                    )
                else:
                    contract.values[key] = value
                continue
            contract.warnings.append(
                f"contract.yaml:{lineno}: 未知配置项 {key}（已忽略，确认是否拼写错误）"
            )
            continue

        # 缩进行：先处理 args 的块列表续行
        if pending_args_indent is not None and current is not None:
            item = re.match(r"^\s*-\s*(.*)$", line)
            if item and _indent(line) > pending_args_indent:
                current["args"].append(item.group(1).strip().strip("\"'"))
                continue
            pending_args_indent = None

        if in_checks:
            item = re.match(r"^\s*-\s*(.*)$", line)
            if item:
                if current is not None and _indent(line) <= current_indent:
                    contract.checks.append(_make_check(current, contract))
                    current = None
                if current is None:
                    current = {"args": []}
                    current_indent = _indent(line)
                    body = item.group(1).strip()
                    if body:
                        key = _set_check_field(current, body, lineno, contract)
                        if key == "args" and not body.split(":", 1)[1].strip():
                            pending_args_indent = current_indent
                    continue
                # 与当前检查同缩进的 "- x" 已在上面结转；更深缩进但冒号前无字段名视为格式错误
                contract.errors.append(f"contract.yaml:{lineno}: checks 条目格式错误")
                continue
            if current is not None:
                text = line.strip()
                key = _set_check_field(current, text, lineno, contract)
                if key == "args" and not text.split(":", 1)[1].strip():
                    pending_args_indent = _indent(line)
                continue
            contract.errors.append(f"contract.yaml:{lineno}: 缩进内容没有所属检查")
            continue

        if current_list is not None:
            item = re.match(r"^\s*-\s*(.+)$", line)
            if not item:
                contract.errors.append(
                    f"contract.yaml:{lineno}: {current_list} 列表项必须以 - 开头"
                )
                continue
            contract.values[current_list].append(item.group(1).strip().strip("\"'"))
            continue
        contract.errors.append(f"contract.yaml:{lineno}: 缩进内容没有所属配置项")

    if current is not None:
        contract.checks.append(_make_check(current, contract))
    return contract


def _set_check_field(
    target: dict[str, Any], text: str, lineno: int, contract: Contract
) -> str | None:
    match = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$", text)
    if not match:
        contract.errors.append(f"contract.yaml:{lineno}: 检查配置无法解析：{text}")
        return None
    key, raw = match.group(1), match.group(2).strip()
    if key not in CHECK_FIELDS:
        contract.errors.append(f"contract.yaml:{lineno}: checks 不支持字段 {key}")
        return None
    if key == "args":
        target["args"] = _parse_inline_list(raw) if raw else []
    elif key == "enabled":
        value = _scalar_value(raw)
        if not isinstance(value, bool):
            contract.errors.append(f"contract.yaml:{lineno}: enabled 必须是 true/false")
        else:
            target["enabled"] = value
    elif key == "timeout":
        value = _scalar_value(raw)
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            contract.errors.append(f"contract.yaml:{lineno}: timeout 必须是正整数")
        else:
            target["timeout"] = value
    else:
        target[key] = _scalar_value(raw)
    return key


def _make_check(raw: dict[str, Any], contract: Contract) -> CheckSpec:
    check_id = str(raw.get("id", "")).strip()
    runtime = str(raw.get("runtime", "")).strip()
    path = str(raw.get("path", "")).strip()
    name = str(raw.get("name", "")).strip()
    args = raw.get("args", [])
    enabled = raw.get("enabled", True)
    timeout = raw.get("timeout", 120)
    if not check_id or not runtime or not path:
        contract.errors.append(
            f"contract.yaml: checks 条目（id={check_id or '?'}）必须同时有 id、runtime、path"
        )
    if runtime and runtime not in RUNTIMES:
        contract.errors.append(
            f"contract.yaml: 检查 {check_id} 的 runtime 非法：{runtime}（允许 {'/'.join(sorted(RUNTIMES))}）"
        )
    if not isinstance(args, list):
        args = []
    valid_timeout = (
        isinstance(timeout, int) and not isinstance(timeout, bool) and timeout > 0
    )
    return CheckSpec(
        check_id=check_id or "unnamed",
        runtime=runtime,
        path=path,
        name=name,
        args=[str(item) for item in args],
        timeout=timeout if valid_timeout else 120,
        enabled=enabled if isinstance(enabled, bool) else True,
        description=str(raw.get("description", "")),
    )