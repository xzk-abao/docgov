#!/usr/bin/env python3
"""docgov 命令行：init / check / run / audit / sync / doctor / hook / agent-hook / version。"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import TOOL_NAME, __version__
from .checks import contract as contract_check
from .config import parse_contract
from .gitutil import git_output
from .manifest import (
    MANIFEST_REL,
    apply_mode,
    apply_sync,
    build_manifest,
    doctor,
    load_manifest,
    managed_sources,
    plan_sync,
    sha256_file,
)
from .runner import format_report, run_all

SKELETON = Path(__file__).resolve().parent.parent / "templates" / "skeleton"
CHANGES_INDEX = """# 变更记录索引

一个变更一个独立目录，目录内放 `README.md`（背景、改动、验证、回滚）。

| 日期 | 变更 | 说明 |
|---|---|---|
"""
INCIDENTS_INDEX = """# 故障排查索引

一个故障一个独立目录，目录内放 `README.md`（现象、根因、修复、验证、复发处理）。

| 日期 | 故障 | 状态 |
|---|---|---|
"""
BRACKET_PLACEHOLDER = re.compile(
    r"\[(?:你的名字|项目名|仓库名|路径|主分支|测试命令|构建命令|lint 命令|待填|填写[^\]]*|\.\.\.)\]"
)
ANGLE_PLACEHOLDER = re.compile(r"<(?:repo|path|branch)>")
INLINE_CODE = re.compile(r"`[^`\n]*`")
FENCED_CODE = re.compile(r"```.*?```", re.S)


@dataclass
class InitResult:
    target: Path
    created: list[str] = field(default_factory=list)
    overwritten: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    hooks_configured: bool = False
    subrepo_hooks_configured: list[str] = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        return 1 if self.errors else 0


@dataclass
class AuditResult:
    target: Path
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    plan: list[str] = field(default_factory=list)
    coverage: list[str] = field(default_factory=list)
    missing_checks: list[str] = field(default_factory=list)
    registered: list[str] = field(default_factory=list)


def _existing_git_hooks(target: Path) -> list[str]:
    hooks_dir = target / ".git" / "hooks"
    if not hooks_dir.is_dir():
        return []
    return sorted(
        path.name
        for path in hooks_dir.iterdir()
        if path.is_file() and not path.name.endswith(".sample")
    )


def _git_subrepos(target: Path) -> list[str]:
    try:
        children = list(target.iterdir())
    except OSError:
        return []
    return sorted(
        child.name
        for child in children
        if child.is_dir() and (child / ".git").exists()
    )


def _unhooked_git_subrepos(target: Path) -> list[str]:
    return [
        name
        for name in _git_subrepos(target)
        if git_output(target / name, "config", "--get", "core.hooksPath")
        != "../scripts/git-hooks"
    ]


def _write_new(
    target: Path,
    rel: str,
    text: str,
    *,
    dry_run: bool,
    created: list[str],
    skipped: list[str],
) -> None:
    path = target / rel
    if path.exists():
        skipped.append(rel)
        return
    created.append(rel)
    if dry_run:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _render_readme(name: str, owner: str, today: dt.date) -> str:
    text = (SKELETON / "README.template.md").read_text(encoding="utf-8")
    review_due = today + dt.timedelta(days=90)
    text = text.replace("[你的名字]", owner).replace("[项目名]", name)
    text = text.replace("YYYY-MM-DD", str(today), 1)
    text = text.replace("YYYY-MM-DD", str(review_due), 1)
    return text


def _render_agents(name: str, branch: str) -> str:
    text = (SKELETON / "AGENTS.template.md").read_text(encoding="utf-8")
    return text.replace("<repo>", name).replace("<branch>", branch)


def _install_subrepo_hooks(target: Path, result: InitResult, *, dry_run: bool) -> None:
    for name in _git_subrepos(target):
        repo = target / name
        current = git_output(repo, "config", "--get", "core.hooksPath")
        if current == "../scripts/git-hooks":
            result.subrepo_hooks_configured.append(name)
            continue
        if current:
            result.warnings.append(
                f"git 子仓 {name} 已有 core.hooksPath={current}，未覆盖；请合并根 pre-commit"
            )
            continue
        existing = _existing_git_hooks(repo)
        if existing:
            result.warnings.append(
                f"git 子仓 {name} 已有 .git/hooks 钩子：{', '.join(existing)}；未设置 core.hooksPath"
            )
            continue
        if dry_run:
            result.warnings.append(f"dry-run：未为 git 子仓 {name} 设置 core.hooksPath")
            continue
        if git_output(repo, "config", "core.hooksPath", "../scripts/git-hooks") is None:
            result.warnings.append(f"git 子仓 {name} 设置 core.hooksPath 失败")
        else:
            result.subrepo_hooks_configured.append(name)


def init_repo(
    target: Path,
    *,
    name: str | None = None,
    owner: str | None = None,
    dry_run: bool = False,
    force: bool = False,
    install_hooks: bool = True,
    subrepo_hooks: bool = False,
    include_docs: bool = True,
) -> InitResult:
    target = Path(target).resolve()
    result = InitResult(target=target)
    # 只有全新的空目录才补 .gitignore，避免往已有项目根塞额外文件
    fresh_target = (not target.exists()) or (target.is_dir() and not any(target.iterdir()))
    if not target.exists() and not dry_run:
        target.mkdir(parents=True)
    if not target.is_dir() and not dry_run:
        result.errors.append(f"项目根不是目录：{target}")
        return result
    name = name or target.name
    owner = owner or git_output(target, "config", "--get", "user.name") or "repo-owner"
    branch = (
        git_output(target, "symbolic-ref", "--short", "HEAD")
        or git_output(target, "config", "--get", "init.defaultBranch")
        or "main"
    )
    today = dt.date.today()

    contract_text = (SKELETON / "contract.yaml.example").read_text(encoding="utf-8")
    if not include_docs:
        # 去掉对 docs 目录的显式包含，避免 --no-docs 时检查因路径不存在而配置失败
        contract_text = re.sub(r"^[ \t]*-[ \t]+docs[ \t]*\n", "", contract_text, flags=re.M)

    skeleton_files = {
        "README.md": _render_readme(name, owner, today),
        "AGENTS.md": _render_agents(name, branch),
        "CLAUDE.md": (SKELETON / "CLAUDE.template.md").read_text(encoding="utf-8"),
        "contract.yaml": contract_text,
        "scripts/README.md": (SKELETON / "scripts-README.template.md").read_text(encoding="utf-8"),
    }
    if fresh_target:
        skeleton_files[".gitignore"] = ".tmp/\n__pycache__/\n*.pyc\n"
    if include_docs:
        skeleton_files["docs/changes/README.md"] = CHANGES_INDEX
        skeleton_files["docs/incidents/README.md"] = INCIDENTS_INDEX

    for rel, text in skeleton_files.items():
        _write_new(
            target,
            rel,
            text,
            dry_run=dry_run,
            created=result.created,
            skipped=result.skipped,
        )

    mapping = managed_sources()
    conflicts: list[str] = []
    planned_writes: list[tuple[str, Path, str]] = []
    for rel, source in sorted(mapping.items()):
        dest = target / rel
        desired_hash = sha256_file(source)
        if dest.is_file():
            if sha256_file(dest) == desired_hash:
                result.skipped.append(rel)
                continue
            if not force:
                conflicts.append(rel)
                continue
            result.overwritten.append(rel)
        else:
            result.created.append(rel)
        planned_writes.append((rel, source, desired_hash))

    if conflicts:
        result.errors.append(
            "以下托管文件已存在且内容不同，未覆盖："
            + "、".join(conflicts)
            + "（确认后加 --force 覆盖，或先备份/迁移本地改动）"
        )
        return result

    if not dry_run:
        for rel, source, _ in planned_writes:
            dest = target / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(source.read_bytes().replace(b"\r\n", b"\n"))
            apply_mode(dest, rel)
        manifest = build_manifest()
        manifest_file = target / MANIFEST_REL
        manifest_file.parent.mkdir(parents=True, exist_ok=True)
        manifest_file.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )

    if install_hooks and (target / ".git").exists():
        if dry_run:
            result.warnings.append("dry-run：未执行 git config core.hooksPath")
        else:
            current = git_output(target, "config", "--get", "core.hooksPath")
            if current == "scripts/git-hooks":
                result.hooks_configured = True
            elif current:
                result.warnings.append(
                    f"已有 core.hooksPath={current}，未覆盖；请把 scripts/git-hooks/pre-commit 合并进现有钩子"
                )
            else:
                existing = _existing_git_hooks(target)
                if existing:
                    result.warnings.append(
                        f"已有 .git/hooks 钩子：{', '.join(existing)}；未设置 core.hooksPath；"
                        "请手动合并 scripts/git-hooks/pre-commit"
                    )
                elif git_output(target, "config", "core.hooksPath", "scripts/git-hooks") is None:
                    result.warnings.append("设置 core.hooksPath 失败；请手动执行 git config")
                else:
                    result.hooks_configured = True

    if subrepo_hooks:
        _install_subrepo_hooks(target, result, dry_run=dry_run)

    if install_hooks and not (target / ".git").exists():
        git_subrepos = _git_subrepos(target)
        missing = _unhooked_git_subrepos(target)
        if missing:
            result.warnings.append(
                f"项目根不是 git 仓库；{len(git_subrepos)} 个 git 子仓中 {len(missing)} 个未挂 pre-commit："
                f"{', '.join(missing)}（非 Git 子目录不需要提交钩子；可用 --subrepo-hooks 挂载）"
            )
    return result


def audit_repo(target: Path) -> AuditResult:
    target = Path(target).resolve()
    result = AuditResult(target=target)
    if not target.is_dir():
        result.errors.append(f"路径不是目录：{target}")
        return result

    contract = parse_contract(target / "contract.yaml")
    outcome = contract_check.run(target, contract)
    result.errors.extend(item.message for item in outcome.diagnostics if item.severity == "error")
    result.warnings.extend(item.message for item in outcome.diagnostics if item.severity == "warning")
    result.warnings.extend(contract.warnings)

    slot_map = (
        ("项目契约", "contract"),
        ("工作区", "workspace"),
        ("信息保鲜", "freshness"),
        ("内部链接", "links"),
    )
    enabled_builtin = {
        spec.path for spec in contract.enabled_checks() if spec.runtime == "builtin"
    }
    result.coverage = [label for label, name in slot_map if name in enabled_builtin]
    result.missing_checks = [label for label, name in slot_map if name not in enabled_builtin]
    result.registered = [
        f"{spec.check_id} ({spec.runtime}:{spec.path})" for spec in contract.enabled_checks()
    ]

    if not (target / "contract.yaml").is_file():
        result.warnings.append("缺少 contract.yaml（根契约配置）；运行 init 生成")
    if not (target / "scripts" / "doc_health.py").is_file():
        result.warnings.append("缺少 scripts/doc_health.py；运行 init 生成自动体检入口")

    manifest, manifest_error = load_manifest(target)
    if manifest_error:
        result.warnings.append(manifest_error)

    # 未登记的本地脚本：不会被自动执行，必须报给审计人
    registered_paths = {
        spec.path.replace("\\", "/").lstrip("./")
        for spec in contract.checks
    }
    local_dir = target / "scripts" / "local"
    if local_dir.is_dir():
        for path in sorted(local_dir.rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            rel = path.relative_to(target).as_posix()
            if rel not in registered_paths:
                result.warnings.append(
                    f"本地脚本未在 contract.yaml checks 登记，不会被执行：{rel}"
                )

    if (target / ".git").exists():
        hooks_path = git_output(target, "config", "--get", "core.hooksPath")
        if hooks_path == "scripts/git-hooks":
            pass
        elif hooks_path:
            result.warnings.append(
                f"已有 core.hooksPath={hooks_path}，未使用 docgov 钩子；请合并 scripts/git-hooks/pre-commit"
            )
        else:
            result.warnings.append("提交钩子未安装：git config core.hooksPath scripts/git-hooks")
    else:
        subrepos = _git_subrepos(target)
        if subrepos:
            missing = _unhooked_git_subrepos(target)
            if missing:
                result.warnings.append(
                    f"项目根不是 git；{len(subrepos)} 个 git 子仓中 {len(missing)} 个未挂 pre-commit："
                    f"{', '.join(missing)}；可用 docgov.py init <path> --subrepo-hooks 挂载"
                )

    extras = sorted(
        p.name for p in target.glob("README*.md") if p.name.lower() != "readme.md" and p.is_file()
    )
    if extras:
        result.warnings.append(
            f"发现多个入口文件：{', '.join(extras)}；确认哪个是权威，其余归档并加指针"
        )

    for name in ("README.md", "AGENTS.md"):
        path = target / name
        if not path.is_file():
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        try:
            text = data.decode("utf-8")
            encoding = "utf-8"
        except UnicodeDecodeError:
            try:
                text = data.decode("gbk")
                encoding = "gbk"
            except UnicodeDecodeError:
                text = data.decode("utf-8", errors="replace")
                encoding = "invalid"
        if encoding == "gbk":
            result.warnings.append(f"{name} 不是 UTF-8（检测为 GBK）；建议转成 UTF-8")
        elif encoding == "invalid":
            result.warnings.append(f"{name} 编码无法识别，非法字节已替换；建议转成 UTF-8")
        found = {match.group(0) for match in BRACKET_PLACEHOLDER.finditer(text)}
        plain = INLINE_CODE.sub("", FENCED_CODE.sub("", text))
        found.update(match.group(0) for match in ANGLE_PLACEHOLDER.finditer(plain))
        if found:
            result.warnings.append(f"{name} 存在未填占位：{'、'.join(sorted(found))}")
        if name == "README.md" and "YYYY-MM-DD" in plain:
            result.warnings.append("README.md 仍有 YYYY-MM-DD 占位")

    add_plan = result.plan.append
    if result.errors:
        add_plan("按契约检查输出逐条修复，再跑 `python scripts/doc_health.py` 确认 0 错")
    if result.missing_checks:
        add_plan(
            "在 contract.yaml 的 checks 注册缺失槽位："
            + "、".join(result.missing_checks)
        )
    if manifest_error:
        add_plan(
            f'安装/升级托管基座：`python docgov.py init "{target.as_posix()}" --force`'
            "（仅覆盖托管的 scripts/docgov、doc_health.py、check_contract.py、pre-commit）"
        )
    if any("未在 contract.yaml checks 登记" in item for item in result.warnings):
        add_plan("把 scripts/local/ 下的本地检查登记到 contract.yaml 的 checks，或移出该目录")
    if any("提交钩子未安装" in item for item in result.warnings):
        add_plan(f'安装提交钩子：`git -C "{target.as_posix()}" config core.hooksPath scripts/git-hooks`')
    if any("未挂 pre-commit" in item for item in result.warnings):
        add_plan(f'挂 git 子仓钩子：`python docgov.py init "{target.as_posix()}" --subrepo-hooks`')
    if any("已有 core.hooksPath" in item for item in result.warnings):
        add_plan("已有自定义 core.hooksPath；请把 scripts/git-hooks/pre-commit 合并进现有钩子")
    if not result.plan:
        if result.warnings:
            add_plan(f"规则检查通过，但有 {len(dict.fromkeys(result.warnings))} 条警告需人工确认")
        else:
            add_plan(
                f"契约检查通过；已登记 {len(result.registered)} 项检查（{'；'.join(result.registered)}）；"
                "完整结果以 `python scripts/doc_health.py` 为准"
            )
    result.errors = list(dict.fromkeys(result.errors))
    result.warnings = list(dict.fromkeys(result.warnings))
    return result


def _cmd_init(args: argparse.Namespace) -> int:
    result = init_repo(
        Path(args.path),
        name=args.name,
        owner=args.owner,
        dry_run=args.dry_run,
        force=args.force,
        install_hooks=not args.no_hooks,
        subrepo_hooks=args.subrepo_hooks,
        include_docs=not args.no_docs,
    )
    prefix = "[dry-run] " if args.dry_run else ""
    print(f"{prefix}初始化 {result.target}")
    for rel in result.created:
        print(f"  [create] {rel}")
    for rel in result.overwritten:
        print(f"  [update] {rel}")
    for rel in result.skipped:
        print(f"  [skip]   {rel}（已存在，未覆盖）")
    if result.hooks_configured:
        print("  [hook]   core.hooksPath=scripts/git-hooks")
    if result.subrepo_hooks_configured:
        print(
            "  [hook]   git 子仓 core.hooksPath=../scripts/git-hooks："
            + ", ".join(result.subrepo_hooks_configured)
        )
    for item in result.errors:
        print(f"  [FAIL]   {item}")
    for item in result.warnings:
        print(f"  [warn]   {item}")
    if result.exit_code == 0 and not result.errors:
        print("\n下一步：")
        print("  1. 填写 README 的「快速开始」「目录地图」与 AGENTS 的验证命令")
        print(f"  2. cd {result.target} && python scripts/doc_health.py")
    return result.exit_code


def _cmd_check(args: argparse.Namespace) -> int:
    path = Path(args.path).resolve()
    contract = parse_contract(path / "contract.yaml")
    outcome = contract_check.run(path, contract, strict=args.strict)
    contract_check.apply_contract_warnings(outcome, contract, strict=args.strict)
    print(contract_check.render_result(path, outcome, as_json=args.json))
    return outcome.exit_code


def _cmd_run(args: argparse.Namespace) -> int:
    report = run_all(Path(args.path))
    if args.json:
        print(json.dumps(report.to_json(), ensure_ascii=False, indent=2))
    else:
        print(format_report(report))
    return report.exit_code


def _cmd_audit(args: argparse.Namespace) -> int:
    result = audit_repo(Path(args.path))
    ok = not result.errors and not (args.strict and result.warnings)
    if args.json:
        print(
            json.dumps(
                {
                    "target": str(result.target),
                    "errors": result.errors,
                    "warnings": result.warnings,
                    "plan": result.plan,
                    "coverage": {
                        "installed": result.coverage,
                        "missing": result.missing_checks,
                        "registered": result.registered,
                    },
                    "ok": ok,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(f"审计 {result.target}")
        coverage_text = f"{len(result.coverage)}/4"
        if result.coverage:
            coverage_text += f"（{'、'.join(result.coverage)}）"
        if result.missing_checks:
            coverage_text += f"；缺少：{'、'.join(result.missing_checks)}"
        print(f"内置检查覆盖：{coverage_text}")
        if result.registered:
            print(f"已登记检查：{'；'.join(result.registered)}")
        for item in result.errors:
            print(f"  [FAIL] {item}")
        for item in result.warnings:
            print(f"  [WARN] {item}")
        print("迁移计划：")
        for index, step in enumerate(result.plan, 1):
            print(f"  {index}. {step}")
        print(f"结论：{len(result.errors)} 个错误，{len(result.warnings)} 个警告")
    return 0 if ok else 1


def _print_plans(plans, *, show_diff: bool = True) -> None:
    labels = {
        "create": "[create]",
        "update": "[update]",
        "locally-modified": "[CONFLICT 本地改动]",
        "unchanged": "[same]",
    }
    for item in plans:
        if item.action == "unchanged":
            continue
        print(f"  {labels.get(item.action, item.action)} {item.rel}")
        if show_diff and item.diff:
            for line in item.diff.splitlines()[:60]:
                print(f"    {line}")
            if len(item.diff.splitlines()) > 60:
                print("    …（diff 过长已截断）")


def _cmd_sync(args: argparse.Namespace) -> int:
    target = Path(args.path).resolve()
    plan = plan_sync(target, force=False)
    if plan.errors:
        for item in plan.errors:
            print(f"[FAIL] {item}")
        return 2
    if args.check:
        print(f"同步检查：{target}")
        if not plan.has_changes:
            print("  已与工具仓一致")
            return 0
        _print_plans(plan.plans)
        if plan.conflicts:
            print("  结论：存在本地改动冲突，同步不会自动覆盖；确认后用 --force 覆盖托管文件")
        else:
            print("  结论：有可同步的更新")
        return plan.exit_code

    if plan.conflicts and not args.force:
        print(f"同步中止：{target}")
        _print_plans(plan.conflicts)
        print("  存在本地改动冲突，未写入任何文件；确认后用 --force 覆盖托管文件")
        return 1

    effective = plan_sync(target, force=args.force)
    if effective.errors:
        for item in effective.errors:
            print(f"[FAIL] {item}")
        return 2
    if effective.has_changes:
        print(f"同步：{target}")
        _print_plans(effective.plans)
    result = apply_sync(effective)
    if result.written:
        print(f"  已写入 {len(result.written)} 个托管文件，清单 {MANIFEST_REL} 已更新")
    else:
        print(f"  托管文件已是最新，清单 {MANIFEST_REL} 已核对")
    return result.exit_code


def _cmd_agent_hook_check(args: argparse.Namespace) -> int:
    from .agent_hook import STATUS_LABELS, check_hook, template_path

    dsh_hooks = args.dsh_hooks or os.environ.get("DOCGOV_DSH_HOOKS")
    items, errors = check_hook(
        claude_settings=args.claude_settings,
        codex_hooks=args.codex_hooks,
        dsh_hooks=dsh_hooks,
    )
    print(f"Agent 钩子检查：{template_path()}")
    for item in items:
        label = STATUS_LABELS.get(item.status, "[FAIL]")
        print(f"  {label} {item.label}（{item.config}）：{item.message}")
    for item in errors:
        print(f"  [FAIL] {item}")
    if errors:
        return 2
    problems = sum(1 for item in items if item.status not in {"ok", "skipped"})
    if problems:
        print(f"结论：{problems} 个问题")
        return 1
    print("结论：一致")
    return 0


def _cmd_agent_hook_install(args: argparse.Namespace) -> int:
    from .agent_hook import SCRIPT_NAME, install_hook, register_hook, template_path

    dsh_hooks = args.dsh_hooks or os.environ.get("DOCGOV_DSH_HOOKS")
    items, errors = install_hook(
        target_dir=args.dir,
        claude_settings=args.claude_settings,
        codex_hooks=args.codex_hooks,
        dsh_hooks=dsh_hooks,
    )
    print(f"Agent 钩子安装：{template_path()}")
    for item in items:
        label = "[written]" if item.status == "written" else "[unchanged]"
        print(f"  {label} {item.script}：{item.message}")
    for item in errors:
        print(f"  [FAIL] {item}")
    if errors:
        return 2
    written = sum(1 for item in items if item.status == "written")
    if not args.register:
        print(f"结论：写入 {written} 个副本；Agent 的 JSON 配置未改动")
        return 0
    print(f"结论：写入 {written} 个副本")
    target = Path(args.dir) / SCRIPT_NAME if args.dir else (items[0].script if items else None)
    if target is None:
        print("  [FAIL] 无法确定要登记的脚本路径")
        return 2
    reg_items, reg_errors = register_hook(
        target,
        claude_settings=args.claude_settings,
        codex_hooks=args.codex_hooks,
        dsh_hooks=dsh_hooks,
    )
    print("Agent 钩子注册：")
    for item in reg_items:
        if item.status == "updated":
            label = "[updated]"
        elif item.status == "unchanged":
            label = "[unchanged]"
        else:
            label = "[SKIP]"
        print(f"  {label} {item.label}（{item.config}）：{item.message}")
    for item in reg_errors:
        print(f"  [FAIL] {item}")
    if reg_errors:
        return 2
    updated = sum(1 for item in reg_items if item.status == "updated")
    print(f"结论：更新 {updated} 个配置文件，其余未改动")
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    target = Path(args.path).resolve()
    errors, warnings, info = doctor(target)
    print(f"健康检查：{target}")
    print(
        f"  Python {sys.version_info.major}.{sys.version_info.minor}；"
        f"工具版本 {info.get('tool_version', '(未安装)')}；"
        f"上游提交 {str(info.get('upstream_commit', '(未知)'))[:12]}"
        + ("（安装时工具仓有未提交改动）" if info.get("upstream_dirty") else "")
    )
    print(
        f"  已登记检查 {info.get('checks_registered', 0)} 项，启用 {info.get('checks_enabled', 0)} 项"
    )
    for item in info.get("checks", []):
        print(f"    - {item}")
    for item in errors:
        print(f"  [FAIL] {item}")
    for item in warnings:
        print(f"  [WARN] {item}")
    print(
        f"结论：{len(errors)} 个错误，{len(warnings)} 个警告"
        + ("，健康" if not errors else "，需要处理")
    )
    return 1 if errors else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="docgov",
        description=f"{TOOL_NAME} {__version__}：项目根文档治理工具",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    init_p = sub.add_parser("init", help="安装/初始化项目托管基座与契约骨架")
    init_p.add_argument("path")
    init_p.add_argument("--name", help="项目名，默认取目录名")
    init_p.add_argument("--owner", help="owner，默认取 git user.name")
    init_p.add_argument("--dry-run", action="store_true", help="只预览，不写文件")
    init_p.add_argument(
        "--force",
        action="store_true",
        help="覆盖内容不同的托管文件（scripts/docgov、doc_health.py、check_contract.py、pre-commit）",
    )
    init_p.add_argument("--no-hooks", action="store_true", help="不设置 core.hooksPath")
    init_p.add_argument(
        "--subrepo-hooks",
        action="store_true",
        help="让项目根下的独立 git 子仓共用根 scripts/git-hooks/pre-commit",
    )
    init_p.add_argument("--no-docs", action="store_true", help="不创建 docs/changes|incidents 索引")

    check_p = sub.add_parser("check", help="只跑项目契约检查")
    check_p.add_argument("path")
    check_p.add_argument("--json", action="store_true", help="输出 JSON")
    check_p.add_argument("--strict", action="store_true", help="警告也算失败")

    run_p = sub.add_parser("run", help="按 contract.yaml 的 checks 注册表跑全部检查")
    run_p.add_argument("path")
    run_p.add_argument("--json", action="store_true", help="输出 JSON")

    audit_p = sub.add_parser("audit", help="审计已有项目的治理缺口")
    audit_p.add_argument("path")
    audit_p.add_argument("--json", action="store_true", help="输出 JSON")
    audit_p.add_argument("--strict", action="store_true", help="警告也算失败")

    sync_p = sub.add_parser("sync", help="检查/同步托管文件与清单")
    sync_p.add_argument("path")
    sync_mode = sync_p.add_mutually_exclusive_group()
    sync_mode.add_argument("--check", action="store_true", help="只检查差异，不写入")
    sync_mode.add_argument("--force", action="store_true", help="覆盖被本地改动的托管文件")

    doctor_p = sub.add_parser("doctor", help="诊断安装、清单与检查注册表")
    doctor_p.add_argument("path")

    hook_p = sub.add_parser("hook", help="agent 编辑钩子：防抖执行项目体检")
    hook_p.add_argument("path", nargs="?")
    hook_p.add_argument("--debounce", type=float, default=None, help="防抖秒数；0 表示每次都跑")
    hook_p.add_argument("--full", action="store_true", help="跳过防抖，立即检查")
    hook_p.add_argument("--quiet", action="store_true", help="失败时不输出报告")

    agent_p = sub.add_parser("agent-hook", help="检查/安装机器级 Agent 钩子脚本副本")
    agent_sub = agent_p.add_subparsers(dest="agent_hook_command", required=True)
    agent_check_p = agent_sub.add_parser("check", help="只检查副本与模板是否一致，不写入")
    agent_install_p = agent_sub.add_parser("install", help="把模板复制到全局钩子脚本位置")
    for item in (agent_check_p, agent_install_p):
        item.add_argument("--claude-settings", help="Claude Code 配置文件，默认 ~/.claude/settings.json")
        item.add_argument("--codex-hooks", help="Codex 配置文件，默认 ~/.codex/hooks.json")
        item.add_argument(
            "--dsh-hooks",
            help="DSH 的 Claude 风格钩子配置文件（dsh-hooks.json）；未指定时读 DOCGOV_DSH_HOOKS",
        )
    agent_install_p.add_argument("--dir", help="目标目录；默认按配置中已注册的脚本路径推断")
    agent_install_p.add_argument(
        "--register",
        action="store_true",
        help="同时把脚本登记到 Claude/Codex 配置的 PostToolUse（先备份，结构异常时不写入）",
    )

    sub.add_parser("version", help="显示版本")
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    try:
        if args.command == "init":
            return _cmd_init(args)
        if args.command == "check":
            return _cmd_check(args)
        if args.command == "run":
            return _cmd_run(args)
        if args.command == "audit":
            return _cmd_audit(args)
        if args.command == "sync":
            return _cmd_sync(args)
        if args.command == "doctor":
            return _cmd_doctor(args)
        if args.command == "agent-hook":
            if args.agent_hook_command == "check":
                return _cmd_agent_hook_check(args)
            return _cmd_agent_hook_install(args)
        if args.command == "hook":
            from .hook import main as hook_main

            return hook_main(
                root=Path(args.path) if args.path else None,
                debounce=args.debounce,
                force=args.full,
                quiet=args.quiet,
            )
        print(f"{TOOL_NAME} {__version__}")
        return 0
    except (OSError, FileNotFoundError) as error:
        print(f"[FAIL] {error}", file=sys.stderr)
        return 2