import datetime as dt
import importlib
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from support import make_project, write

from docgov.cli import init_repo
from docgov.config import parse_contract


def _set_contract(root: Path, text: str) -> None:
    (root / "contract.yaml").write_text(text, encoding="utf-8", newline="\n")


def _run(module_name: str, root: Path):
    module = importlib.import_module(f"docgov.checks.{module_name}")
    contract = parse_contract(root / "contract.yaml")
    return module.run(root, contract)


class ContractCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp, self.root = make_project()
        self.addCleanup(self.tmp.cleanup)

    def test_fresh_project_passes(self):
        outcome = _run("contract", self.root)
        self.assertEqual(outcome.exit_code, 0)
        self.assertEqual(outcome.errors(), [])

    def test_missing_required_heading_is_error(self):
        readme = self.root / "README.md"
        readme.write_text(
            readme.read_text(encoding="utf-8").replace("## 事实入口", "## 其他"),
            encoding="utf-8",
        )
        outcome = _run("contract", self.root)
        self.assertEqual(outcome.exit_code, 1)
        self.assertTrue(any("缺少必需小节：事实入口" in d.message for d in outcome.errors()))

    def test_root_temp_file_is_error(self):
        write(self.root, "notes.tmp", "x")
        outcome = _run("contract", self.root)
        self.assertTrue(any("根目录存在临时/草稿文件：notes.tmp" in d.message for d in outcome.errors()))

    def test_unregistered_script_is_blocked_until_indexed(self):
        write(self.root, "scripts/helper.py", "print('hi')\n")
        outcome = _run("contract", self.root)
        self.assertEqual(outcome.exit_code, 1)
        self.assertTrue(any("scripts/ 下未登记脚本：scripts/helper.py" in d.message for d in outcome.errors()))
        readme = self.root / "scripts" / "README.md"
        readme.write_text(readme.read_text(encoding="utf-8") + "\n| `helper.py` | 示例 | - |\n", encoding="utf-8")
        outcome = _run("contract", self.root)
        self.assertFalse(any("未登记脚本" in d.message for d in outcome.errors()))

    def test_managed_package_is_exempt_from_scripts_index(self):
        self.assertTrue((self.root / "scripts" / "docgov" / "runner.py").is_file())
        outcome = _run("contract", self.root)
        self.assertFalse(any("docgov" in d.message for d in outcome.diagnostics))

    def test_claude_adapter_warns_without_import(self):
        (self.root / "CLAUDE.md").write_text("# 适配层\n", encoding="utf-8")
        outcome = _run("contract", self.root)
        self.assertEqual(outcome.exit_code, 0)
        self.assertTrue(any("没有 @AGENTS.md 导入" in d.message for d in outcome.warnings()))

    def test_non_git_root_contract_requirements_match_git_root(self):
        # make_project 的项目根不是 git 仓库；契约要求不应因是否 Git 而降级
        (self.root / "AGENTS.md").unlink()
        outcome = _run("contract", self.root)
        self.assertEqual(outcome.exit_code, 1)
        self.assertTrue(any("缺少 AGENTS.md" in d.message for d in outcome.errors()))

    def test_non_git_root_missing_frontmatter_is_error(self):
        readme = self.root / "README.md"
        text = readme.read_text(encoding="utf-8")
        readme.write_text(text.split("---", 2)[2].lstrip("\n"), encoding="utf-8")
        outcome = _run("contract", self.root)
        self.assertEqual(outcome.exit_code, 1)
        self.assertTrue(any("README frontmatter 缺字段" in d.message for d in outcome.errors()))

    def test_root_entries_allow_silences_non_entry_markdown(self):
        write(self.root, "extra.md", "# extra\n")
        contract_path = self.root / "contract.yaml"
        text = contract_path.read_text(encoding="utf-8").replace(
            "root_entries: []", "root_entries:\n  - extra.md"
        )
        contract_path.write_text(text, encoding="utf-8", newline="\n")
        outcome = _run("contract", self.root)
        self.assertFalse(any("extra.md" in d.message for d in outcome.diagnostics))

    @unittest.skipUnless(shutil.which("git"), "git not installed")
    def test_governance_root_ignores_outer_agents(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        outer = Path(tmp.name) / "outer"
        outer.mkdir()
        subprocess.run(["git", "init", "-q", str(outer)], check=True, capture_output=True)
        write(outer, "AGENTS.md", "# outer\n\n## 命令\n\n## 边界\n")
        root = outer / "proj"
        self.assertEqual(init_repo(root, install_hooks=False).exit_code, 0)
        outcome = _run("contract", root)
        self.assertFalse(any("父契约" in d.message for d in outcome.diagnostics))

    def test_child_agents_requires_real_link_not_template_boilerplate(self):
        sub = self.root / "sub"
        sub.mkdir()
        template = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        (sub / "AGENTS.md").write_text(template, encoding="utf-8")
        outcome = _run("contract", sub)
        self.assertTrue(any("缺少父契约链接" in d.message for d in outcome.errors()))

        (sub / "AGENTS.md").write_text(
            "父契约：[../AGENTS.md](../AGENTS.md)\n\n" + template, encoding="utf-8"
        )
        outcome = _run("contract", sub)
        self.assertEqual(outcome.exit_code, 0, [d.message for d in outcome.diagnostics])
        self.assertEqual(outcome.errors(), [])


class WorkspaceCheckTest(unittest.TestCase):
    BASE = (
        "root_allow: []\n"
        "root_entries: []\n"
        "scan_dirs:\n"
        "  - docs\n"
        "  - scripts\n"
        "data_dirs: []\n"
        "ignore: []\n"
        "checks:\n"
        "  - id: workspace\n"
        "    runtime: builtin\n"
        "    path: workspace\n"
    )

    def setUp(self):
        self.tmp, self.root = make_project()
        self.addCleanup(self.tmp.cleanup)
        _set_contract(self.root, self.BASE)

    def test_unregistered_root_dir_warns_and_can_be_registered(self):
        (self.root / "randomdir").mkdir()
        outcome = _run("workspace", self.root)
        self.assertTrue(any("根目录存在未登记目录：randomdir/" in d.message for d in outcome.warnings()))
        _set_contract(self.root, self.BASE.replace("root_entries: []", "root_entries:\n  - randomdir"))
        outcome = _run("workspace", self.root)
        self.assertFalse(any("randomdir" in d.message for d in outcome.diagnostics))

    def test_junk_and_data_dirs(self):
        write(self.root, "scripts/tmp.log", "log")
        (self.root / "data").mkdir()
        write(self.root, "data/big.log", "x" * 1024)
        text = self.BASE.replace("data_dirs: []", "data_dirs:\n  - data")
        _set_contract(self.root, text)
        outcome = _run("workspace", self.root)
        messages = [d.message for d in outcome.diagnostics]
        self.assertTrue(any("疑似临时/日志文件：scripts/tmp.log" in m for m in messages))
        self.assertFalse(any("data/big.log" in m for m in messages))

    def test_non_git_subproject_is_scanned_via_scan_dirs(self):
        (self.root / "subproj").mkdir()
        write(self.root, "subproj/tmp.log", "log")
        text = self.BASE.replace("  - scripts\n", "  - scripts\n  - subproj\n")
        _set_contract(self.root, text)
        outcome = _run("workspace", self.root)
        messages = [d.message for d in outcome.diagnostics]
        self.assertTrue(any("疑似临时/日志文件：subproj/tmp.log" in m for m in messages))
        self.assertFalse(any("未提交" in m for m in messages))

    def test_large_file_warn_and_error_thresholds(self):
        text = self.BASE + "workspace_large_warn_mb: 1\nworkspace_large_error_mb: 2\n"
        _set_contract(self.root, text)
        write(self.root, "scripts/mid.bin", "x" * (1200 * 1024))
        outcome = _run("workspace", self.root)
        self.assertTrue(any("大文件" in d.message and "mid.bin" in d.message for d in outcome.warnings()))
        write(self.root, "scripts/huge.bin", "x" * (2200 * 1024))
        outcome = _run("workspace", self.root)
        self.assertEqual(outcome.exit_code, 1)
        self.assertTrue(any("大文件" in d.message and "huge.bin" in d.message for d in outcome.errors()))

    def test_symlink_escape_is_error(self):
        outside_dir = tempfile.TemporaryDirectory()
        self.addCleanup(outside_dir.cleanup)
        outside = Path(outside_dir.name) / "outside.txt"
        outside.write_text("x", encoding="utf-8")
        link = self.root / "scripts" / "escape.md"
        try:
            os.symlink(outside, link, target_is_directory=False)
        except (OSError, NotImplementedError):
            self.skipTest("当前环境不允许创建符号链接")
        outcome = _run("workspace", self.root)
        self.assertTrue(any("符号链接指向项目外：scripts/escape.md" in d.message for d in outcome.errors()))

    def test_root_temp_file_is_not_double_reported(self):
        write(self.root, "notes.tmp", "x")
        outcome = _run("workspace", self.root)
        messages = "\n".join(d.message for d in outcome.diagnostics)
        self.assertNotIn("notes.tmp", messages)

    def test_root_log_file_warns_once(self):
        write(self.root, "debug.log", "x")
        outcome = _run("workspace", self.root)
        messages = [d.message for d in outcome.diagnostics if "debug.log" in d.message]
        self.assertEqual(len(messages), 1, messages)
        self.assertIn("疑似临时/日志文件", messages[0])


class FreshnessCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp, self.root = make_project()
        self.addCleanup(self.tmp.cleanup)
        _set_contract(
            self.root,
            "freshness_include:\n  - guide.md\nfreshness_days: 90\n"
            "checks:\n  - id: freshness\n    runtime: builtin\n    path: freshness\n",
        )

    def test_unmarked_volatile_value_is_reported(self):
        write(self.root, "guide.md", "说明\n当前版本 1.2.3 已安装\n")
        outcome = _run("freshness", self.root)
        self.assertEqual(outcome.exit_code, 1)
        self.assertEqual(len(outcome.diagnostics), 1)
        diag = outcome.diagnostics[0]
        self.assertEqual(diag.code, "FRESH-UNMARKED")
        self.assertEqual((diag.file, diag.line), ("guide.md", 2))
        self.assertIn("版本号", diag.message)

    def test_banner_and_section_markers_exempt(self):
        today = dt.date.today().isoformat()
        write(self.root, "guide.md", f"↳ 源 url: https://example.com · 核对 {today}\n当前版本 1.2.3\n")
        self.assertEqual(_run("freshness", self.root).exit_code, 0)
        write(
            self.root,
            "guide.md",
            f"## 配置 ↳ 源 [[x]] · 核对 {today}\n当前版本 1.2.3\n\n## 其他\n当前版本 4.5.6\n",
        )
        outcome = _run("freshness", self.root)
        self.assertEqual(outcome.exit_code, 1)
        self.assertEqual([d.line for d in outcome.diagnostics], [5])

    def test_stale_check_date_is_reported(self):
        write(self.root, "guide.md", "↳ 源 [[页]] · 核对 2020-01-01\n")
        outcome = _run("freshness", self.root)
        self.assertEqual(outcome.exit_code, 1)
        self.assertEqual(outcome.diagnostics[0].code, "FRESH-STALE")

    def test_code_fence_is_ignored(self):
        write(self.root, "guide.md", "```\n当前版本 1.2.3\n```\n")
        self.assertEqual(_run("freshness", self.root).exit_code, 0)

    def test_inline_code_examples_are_ignored(self):
        write(
            self.root,
            "guide.md",
            "| 1 | 连通 | `curl http://localhost:9008/hif/cloud/times` | 返回 `\"code\":0` |\n"
            "- `org.meteothink:wContour:1.7.1`（jar 齐全，运行期零依赖）\n"
            "命令 `` `版本 1.2.3` 示例 `` 只是示例\n",
        )
        outcome = _run("freshness", self.root)
        self.assertEqual(outcome.exit_code, 0, [d.message for d in outcome.diagnostics])

    def test_values_outside_inline_code_are_still_reported(self):
        write(
            self.root,
            "guide.md",
            "等值面链路：wContour 1.7.1 + GeoTools 33.3 运行正常\n"
            "`cmd --flag` 需要版本 1.2.3 已安装\n"
            "未闭合 ` 版本 4.5.6 已安装\n",
        )
        outcome = _run("freshness", self.root)
        self.assertEqual(outcome.exit_code, 1)
        self.assertEqual([d.line for d in outcome.diagnostics], [1, 2, 3])

    def test_inline_code_does_not_break_markers_or_stale_dates(self):
        today = dt.date.today().isoformat()
        write(
            self.root,
            "guide.md",
            f"`curl http://localhost:9008/x` 当前版本 1.2.3 ↳ 源 [[页]] · 核对 {today}\n"
            "## 配置 ↳ 源 [[页]] · 核对 2020-01-01\n",
        )
        outcome = _run("freshness", self.root)
        self.assertEqual(outcome.exit_code, 1)
        self.assertEqual([d.code for d in outcome.diagnostics], ["FRESH-STALE"])

    def test_dated_directory_is_treated_as_snapshot(self):
        write(self.root, "guide.md", "无害\n")
        _set_contract(
            self.root,
            "freshness_include:\n  - notes\n"
            "checks:\n  - id: freshness\n    runtime: builtin\n    path: freshness\n",
        )
        write(self.root, "notes/2026-09-18-snapshot/README.md", "当前版本 1.2.3\n")
        write(self.root, "notes/2026-09-18-snapshot/sub/current.md", "当前版本 1.2.3\n")
        write(self.root, "notes/keep.md", "无害\n")
        outcome = _run("freshness", self.root)
        self.assertEqual(outcome.exit_code, 0, [d.message for d in outcome.diagnostics])
        self.assertEqual(outcome.stats["files_scanned"], 1)

    def test_excludes_prefix_file_and_dated_names(self):
        write(self.root, "guide.md", "无害\n")
        text = (
            "freshness_include:\n  - guide.md\n  - notes\n"
            "freshness_exclude_prefixes:\n  - notes/old\n"
            "freshness_exclude:\n  - snapshots\n"
            "freshness_exclude_files:\n  - skipme.md\n"
            "checks:\n  - id: freshness\n    runtime: builtin\n    path: freshness\n"
        )
        _set_contract(self.root, text)
        write(self.root, "notes/old/a.md", "当前版本 1.2.3\n")
        write(self.root, "notes/snapshots/b.md", "当前版本 1.2.3\n")
        write(self.root, "notes/skipme.md", "当前版本 1.2.3\n")
        write(self.root, "notes/2026-01-01-daily.md", "当前版本 1.2.3\n")
        write(self.root, "notes/2026-09-18-snapshot/README.md", "当前版本 1.2.3\n")
        write(self.root, "notes/keep.md", "无害\n")
        outcome = _run("freshness", self.root)
        self.assertEqual(outcome.exit_code, 0, [d.message for d in outcome.diagnostics])
        self.assertEqual(outcome.stats["files_scanned"], 2)

    def test_missing_include_or_zero_scan_is_config_failure(self):
        _set_contract(self.root, "checks:\n  - id: f\n    runtime: builtin\n    path: freshness\n")
        outcome = _run("freshness", self.root)
        self.assertEqual(outcome.exit_code, 2)
        self.assertIn("未配置 freshness_include", outcome.output)

        write(self.root, "guide.md", "x")
        _set_contract(
            self.root,
            "freshness_include:\n  - guide.md\nfreshness_exclude_files:\n  - guide.md\n"
            "checks:\n  - id: f\n    runtime: builtin\n    path: freshness\n",
        )
        outcome = _run("freshness", self.root)
        self.assertEqual(outcome.exit_code, 2)
        self.assertIn("扫描 0", outcome.output)

        _set_contract(
            self.root,
            "freshness_include:\n  - nowhere.md\n"
            "checks:\n  - id: f\n    runtime: builtin\n    path: freshness\n",
        )
        outcome = _run("freshness", self.root)
        self.assertEqual(outcome.exit_code, 2)
        self.assertIn("路径不存在", outcome.output)

    def test_no_memory_scanning_in_base(self):
        module = importlib.import_module("docgov.checks.freshness")
        self.assertFalse(hasattr(module, "scan_memory"))
        self.assertFalse(hasattr(module, "default_memory_dir"))

    def test_oversized_file_is_reported_not_silently_skipped(self):
        write(self.root, "guide.md", "x" * (2 * 1024 * 1024 + 10))
        outcome = _run("freshness", self.root)
        self.assertEqual(outcome.exit_code, 1)
        self.assertTrue(any(d.code == "FRESH-SKIPPED" for d in outcome.diagnostics))
        self.assertEqual(outcome.stats["files_skipped"], 1)


class LinksCheckTest(unittest.TestCase):
    BASE = (
        "link_include:\n  - README.md\n  - docs\n"
        "link_wikilinks: off\n"
        "link_anchors: false\n"
        "checks:\n  - id: links\n    runtime: builtin\n    path: links\n"
    )

    def setUp(self):
        self.tmp, self.root = make_project()
        self.addCleanup(self.tmp.cleanup)
        _set_contract(self.root, self.BASE)

    def test_valid_external_anchor_and_code_links_pass(self):
        write(self.root, "docs/b.md", "# B\n")
        write(
            self.root,
            "docs/a.md",
            "[ok](b.md)\n[ext](https://example.com/x)\n[anchor](#section)\n`[x](missing.md)`\n"
            "```\n[x](missing.md)\n```\n",
        )
        outcome = _run("links", self.root)
        self.assertEqual(outcome.exit_code, 0, [d.message for d in outcome.diagnostics])
        self.assertGreater(outcome.stats["links_checked"], 0)

    def test_broken_link_reports_file_and_line(self):
        write(self.root, "docs/a.md", "说明\n[x](missing.md)\n")
        outcome = _run("links", self.root)
        self.assertEqual(outcome.exit_code, 1)
        diag = outcome.diagnostics[0]
        self.assertEqual(diag.code, "LINK-BROKEN")
        self.assertEqual((diag.file, diag.line), ("docs/a.md", 2))
        self.assertIn("(missing.md)", diag.message)

    def test_link_escaping_project_root_is_broken(self):
        write(self.root, "docs/a.md", "[x](../../outside.md)\n")
        outcome = _run("links", self.root)
        self.assertEqual(outcome.exit_code, 1)
        self.assertIn("指向项目外", outcome.diagnostics[0].message)

    def test_percent_encoded_space_resolves(self):
        write(self.root, "docs/my doc.md", "# x\n")
        write(self.root, "docs/a.md", "[x](my%20doc.md)\n")
        self.assertEqual(_run("links", self.root).exit_code, 0)

    def test_wikilinks_ignored_when_mode_off(self):
        write(self.root, "docs/a.md", "[[missing]]\n![[missing.png]]\n")
        self.assertEqual(_run("links", self.root).exit_code, 0)

    def test_obsidian_mode_wikilinks_embeds_attachments_anchors(self):
        text = (
            "link_include:\n  - README.md\n  - docs\n  - 99-Attachments\n"
            "link_wikilinks: obsidian\nlink_anchors: true\n"
            "link_attachments_dir: 99-Attachments\n"
            "checks:\n  - id: links\n    runtime: builtin\n    path: links\n"
        )
        _set_contract(self.root, text)
        write(self.root, "docs/target.md", "# Target\n\n## Section\n")
        write(self.root, "99-Attachments/pic.png", "png")
        write(
            self.root,
            "docs/a.md",
            "[[todo-note]]\n![[target#Section]]\n![[pic.png]]\n",
        )
        outcome = _run("links", self.root)
        self.assertEqual(outcome.exit_code, 0, [d.message for d in outcome.diagnostics])

        write(
            self.root,
            "docs/b.md",
            "![[missing-note]]\n![[target#Nope]]\n![[none.png]]\n",
        )
        outcome = _run("links", self.root)
        self.assertEqual(outcome.exit_code, 1)
        messages = "\n".join(d.message for d in outcome.diagnostics)
        self.assertIn("missing-note", messages)
        self.assertIn("标题不存在", messages)
        self.assertIn("附件不存在", messages)

    def test_missing_include_or_zero_scan_is_config_failure(self):
        _set_contract(self.root, "checks:\n  - id: l\n    runtime: builtin\n    path: links\n")
        outcome = _run("links", self.root)
        self.assertEqual(outcome.exit_code, 2)
        self.assertIn("未配置 link_include", outcome.output)

        (self.root / "empty").mkdir()
        _set_contract(
            self.root,
            "link_include:\n  - empty\n"
            "checks:\n  - id: l\n    runtime: builtin\n    path: links\n",
        )
        outcome = _run("links", self.root)
        self.assertEqual(outcome.exit_code, 2)
        self.assertIn("扫描 0 篇", outcome.output)

        _set_contract(
            self.root,
            "link_include:\n  - nope\n"
            "checks:\n  - id: l\n    runtime: builtin\n    path: links\n",
        )
        outcome = _run("links", self.root)
        self.assertEqual(outcome.exit_code, 2)
        self.assertIn("路径不存在", outcome.output)

    def test_oversized_file_is_reported_not_silently_skipped(self):
        write(self.root, "docs/big.md", "[x](missing.md)\n" + "x" * (2 * 1024 * 1024 + 10))
        outcome = _run("links", self.root)
        self.assertEqual(outcome.exit_code, 1)
        self.assertTrue(any(d.code == "LINK-SKIPPED" for d in outcome.diagnostics))
        self.assertEqual(outcome.stats["files_skipped"], 1)
        self.assertEqual(outcome.stats["links_checked"], 0)

    def test_skipped_note_does_not_report_missing_heading(self):
        text = (
            "link_include:\n  - README.md\n  - docs\n"
            "link_wikilinks: obsidian\nlink_anchors: true\n"
            "checks:\n  - id: links\n    runtime: builtin\n    path: links\n"
        )
        _set_contract(self.root, text)
        write(self.root, "docs/big.md", "# Section\n" + "x" * (2 * 1024 * 1024 + 10))
        write(self.root, "docs/a.md", "![[big#Section]]\n")
        outcome = _run("links", self.root)
        self.assertEqual(outcome.errors(), [])
        self.assertTrue(any(d.code == "LINK-SKIPPED" for d in outcome.diagnostics))
        self.assertFalse(any("标题不存在" in d.message for d in outcome.diagnostics))

    def test_angle_bracket_and_uppercase_scheme_links(self):
        write(self.root, "docs/my doc.md", "# x\n")
        write(self.root, "docs/a.md", "[ok](<my doc.md>)\n[ext](HTTP://example.com/x)\n")
        outcome = _run("links", self.root)
        self.assertEqual(outcome.exit_code, 0, [d.message for d in outcome.diagnostics])


if __name__ == "__main__":
    unittest.main()