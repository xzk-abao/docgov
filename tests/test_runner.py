import json
import os
import sys
import unittest
from pathlib import Path

from support import append_check_contract, make_project, run_health, write

from docgov.config import parse_contract
from docgov.runner import format_report, run_all


def _check_block(check_id, runtime, path, args=None, timeout=10):
    lines = [
        f"  - id: {check_id}",
        f"    runtime: {runtime}",
        f"    path: {path}",
        f"    timeout: {timeout}",
    ]
    if args is not None:
        joined = ", ".join(args)
        lines.append(f"    args: [{joined}]")
    return "\n".join(lines) + "\n"


class RunnerTest(unittest.TestCase):
    def test_all_four_builtin_checks_run_and_pass(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        report = run_all(root)
        self.assertEqual(report.config_errors, [])
        self.assertEqual([item.check_id for item in report.outcomes], [
            "contract", "workspace", "freshness", "links"
        ])
        self.assertEqual(report.exit_code, 0)
        by_id = {item.check_id: item for item in report.outcomes}
        self.assertGreaterEqual(by_id["freshness"].stats["files_scanned"], 1)
        self.assertGreaterEqual(by_id["links"].stats["files_scanned"], 1)
        self.assertGreater(by_id["workspace"].stats["entries_scanned"], 0)

    def test_unregistered_local_script_is_not_executed(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        sentinel = root / "ran.txt"
        write(
            root,
            "scripts/local/boom.py",
            "from pathlib import Path\n"
            f"Path({str(sentinel)!r}).write_text('ran', encoding='utf-8')\n"
            "raise SystemExit(1)\n",
        )
        scripts_readme = root / "scripts" / "README.md"
        scripts_readme.write_text(
            scripts_readme.read_text(encoding="utf-8") + "\n| `boom.py` | 示例 | - |\n",
            encoding="utf-8",
        )
        report = run_all(root)
        self.assertEqual(report.exit_code, 0)
        self.assertFalse(sentinel.exists())

        append_check_contract(root, _check_block("boom", "python", "scripts/local/boom.py"))
        report = run_all(root)
        self.assertTrue(sentinel.exists())
        by_id = {item.check_id: item for item in report.outcomes}
        self.assertEqual(by_id["boom"].exit_code, 1)

    def test_external_jsonl_diagnostics_and_exit_codes(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        write(
            root,
            "scripts/local/diag.py",
            "import json, os, sys\n"
            "print(json.dumps({'schema_version': 1, 'file': 'docs/a.md', 'line': 3,\n"
            "  'severity': 'warning', 'code': 'X1', 'message': '来自本地检查'}, ensure_ascii=False))\n"
            "print(json.dumps({'schema_version': 1, 'file': '', 'line': 0,\n"
            "  'severity': 'error', 'code': 'E1', 'message': os.getcwd()}, ensure_ascii=False))\n"
            "print('plain text line')\n"
            "sys.exit(1)\n",
        )
        append_check_contract(root, _check_block("diag", "python", "scripts/local/diag.py"))
        report = run_all(root)
        self.assertEqual(report.exit_code, 1)
        outcome = next(item for item in report.outcomes if item.check_id == "diag")
        self.assertEqual(outcome.exit_code, 1)
        self.assertEqual(len(outcome.diagnostics), 2)
        self.assertEqual(outcome.diagnostics[0].severity, "warning")
        self.assertEqual(outcome.diagnostics[0].file, "docs/a.md")
        self.assertEqual(outcome.diagnostics[0].line, 3)
        self.assertEqual(outcome.diagnostics[1].message, str(root.resolve()))
        self.assertIn("plain text line", outcome.output)

    def test_exit_code_2_and_unexpected_exit_are_failures(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        write(root, "scripts/local/fail2.py", "import sys\nsys.exit(2)\n")
        write(root, "scripts/local/fail3.py", "import sys\nprint('boom')\nsys.exit(3)\n")
        write(root, "scripts/local/findings.py", "import sys\nsys.exit(1)\n")
        append_check_contract(
            root,
            _check_block("f2", "python", "scripts/local/fail2.py")
            + _check_block("f3", "python", "scripts/local/fail3.py")
            + _check_block("f1", "python", "scripts/local/findings.py"),
        )
        report = run_all(root)
        by_id = {item.check_id: item for item in report.outcomes}
        self.assertEqual(by_id["f2"].exit_code, 2)
        self.assertEqual(by_id["f3"].exit_code, 2)
        self.assertEqual(by_id["f1"].exit_code, 1)
        self.assertTrue(any("未输出 JSONL 诊断" in d.message for d in by_id["f1"].diagnostics))
        self.assertEqual(report.exit_code, 2)

    def test_timeout_is_runtime_failure(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        write(root, "scripts/local/slow.py", "import time\ntime.sleep(10)\n")
        append_check_contract(root, _check_block("slow", "python", "scripts/local/slow.py", timeout=1))
        report = run_all(root)
        outcome = next(item for item in report.outcomes if item.check_id == "slow")
        self.assertEqual(outcome.exit_code, 2)
        self.assertIn("超时", outcome.output)

    def test_missing_registered_script_and_path_escape_are_config_errors(self):
        absolute_path = "C:/Windows/System32/cmd.exe" if os.name == "nt" else "/outside.py"
        for block, expected in (
            (_check_block("missing", "python", "scripts/local/none.py"), "脚本不存在"),
            (_check_block("escape", "python", "../outside.py"), "项目内相对路径"),
            (_check_block("abs", "python", absolute_path), "项目内相对路径"),
            (_check_block("unknown", "builtin", "unknown"), "未知内置检查"),
        ):
            with self.subTest(expected=expected):
                tmp, root = make_project()
                self.addCleanup(tmp.cleanup)
                append_check_contract(root, block)
                report = run_all(root)
                self.assertEqual(report.exit_code, 2)
                self.assertTrue(any(expected in item for item in report.config_errors), report.config_errors)
                self.assertEqual(report.outcomes, [])

    def test_missing_checks_key_duplicate_and_all_disabled_are_config_errors(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        contract = root / "contract.yaml"
        original = contract.read_text(encoding="utf-8")
        contract.write_text(original.split("# 检查注册表：")[0], encoding="utf-8")
        report = run_all(root)
        self.assertEqual(report.exit_code, 2)
        self.assertTrue(any("未登记 checks" in item for item in report.config_errors))

        dup = original + _check_block("links", "builtin", "links")
        contract.write_text(dup, encoding="utf-8")
        report = run_all(root)
        self.assertTrue(any("id 重复" in item for item in report.config_errors))

        disabled = original.replace("  - id: contract", "  - id: contract\n    enabled: false")
        disabled = disabled.replace("  - id: workspace", "  - id: workspace\n    enabled: false")
        disabled = disabled.replace("  - id: freshness", "  - id: freshness\n    enabled: false")
        disabled = disabled.replace("  - id: links\n    name: 内部链接", "  - id: links\n    name: 内部链接\n    enabled: false")
        contract.write_text(disabled, encoding="utf-8")
        report = run_all(root)
        self.assertEqual(report.exit_code, 2)
        self.assertTrue(any("全部被禁用" in item for item in report.config_errors))

    def test_missing_contract_is_config_error(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        (root / "contract.yaml").unlink()
        report = run_all(root)
        self.assertEqual(report.exit_code, 2)
        self.assertTrue(any("缺少 contract.yaml" in item for item in report.config_errors))

    def test_zero_scan_builtin_check_fails(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        contract = root / "contract.yaml"
        text = contract.read_text(encoding="utf-8")
        # docs 下只有被前缀排除的 changes/incidents 两个 README，去掉根 README 后扫描数为 0
        text = text.replace("freshness_include:\n  - README.md\n  - docs\n",
                            "freshness_include:\n  - docs\n")
        contract.write_text(text, encoding="utf-8")
        report = run_all(root)
        outcome = next(item for item in report.outcomes if item.check_id == "freshness")
        self.assertEqual(outcome.exit_code, 2)
        self.assertIn("扫描 0", outcome.output)
        self.assertEqual(report.exit_code, 2)

    def test_cli_health_json(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        proc = run_health(root, "--json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["exit_code"], 0)
        self.assertEqual(len(data["checks"]), 4)

    def test_hook_compat_flag_is_accepted(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        proc = run_health(root, "--hook")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_unknown_config_key_warns_without_failing(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        contract = root / "contract.yaml"
        contract.write_text(
            contract.read_text(encoding="utf-8") + "\nfreshness_days_typ: 90\n",
            encoding="utf-8",
        )
        report = run_all(root)
        self.assertEqual(report.exit_code, 0)
        self.assertTrue(any("freshness_days_typ" in item for item in report.config_warnings))
        text = format_report(report)
        self.assertIn("配置警告", text)
        # 配置警告必须计入总结论，否则会同时显示“有警告”和“0 个警告”
        self.assertIn("结论：0 个错误，1 个警告", text)

    def test_line_zero_location_does_not_render_colon_zero(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        write(
            root,
            "scripts/local/diag0.py",
            "import json\n"
            "print(json.dumps({'schema_version': 1, 'file': 'docs/a.md', 'line': 0,\n"
            "  'severity': 'warning', 'code': 'Z0', 'message': '整篇文件级警告'},\n"
            "  ensure_ascii=False))\n",
        )
        append_check_contract(root, _check_block("diag0", "python", "scripts/local/diag0.py"))
        report = run_all(root)
        text = format_report(report)
        self.assertIn("docs/a.md 整篇文件级警告", text)
        self.assertNotIn("docs/a.md:0", text)

    def test_node_runtime_missing_is_reported_when_registered(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        write(root, "scripts/local/x.mjs", "process.exit(0)\n")
        append_check_contract(root, _check_block("nodecheck", "node", "scripts/local/x.mjs"))
        report = run_all(root)
        if os.name == "nt" and not run_all(root).outcomes:
            self.skipTest("node unavailable")
        outcome = next((item for item in report.outcomes if item.check_id == "nodecheck"), None)
        self.assertIsNotNone(outcome)
        self.assertIn(outcome.exit_code, (0, 2))


if __name__ == "__main__":
    unittest.main()