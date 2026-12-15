import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from support import REPO

from docgov import agent_hook
from docgov.cli import main
from docgov.manifest import sha256_file

TEMPLATE = REPO / "templates" / "agent" / "docgov-on-edit.js"


def write_config(path: Path, script: Path | str, *, event: str = "PostToolUse", quote: bool = True) -> Path:
    command = f'node "{script}"' if quote else f"node {script}"
    data = {
        "hooks": {
            event: [
                {
                    "matcher": "Write|Edit",
                    "hooks": [
                        {"type": "command", "command": command, "timeout": 30},
                    ],
                }
            ]
        }
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def make_env(tmp: Path):
    home = tmp / "home"
    claude = home / ".claude" / "settings.json"
    codex = home / ".codex" / "hooks.json"
    hook_dir = tmp / "hooks"
    hook_dir.mkdir(parents=True)
    script = hook_dir / "docgov-on-edit.js"
    script.write_bytes(TEMPLATE.read_bytes())
    write_config(claude, script)
    write_config(codex, script)
    return home, claude, codex, hook_dir, script


def run_cli(*argv: str) -> tuple[int, str]:
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = main(list(argv))
    return code, buffer.getvalue()


class AgentHookCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home, self.claude, self.codex, self.hook_dir, self.script = make_env(self.root)

    def test_check_passes_when_copy_matches_template(self):
        code, out = run_cli(
            "agent-hook", "check",
            "--claude-settings", str(self.claude),
            "--codex-hooks", str(self.codex),
        )
        self.assertEqual(code, 0)
        self.assertIn("[OK]", out)
        self.assertNotIn("[FAIL]", out)

    def test_check_reports_drift_with_expected_and_actual_hash(self):
        self.script.write_text("// old hook\n", encoding="utf-8", newline="\n")
        expected = sha256_file(TEMPLATE)
        actual = sha256_file(self.script)
        code, out = run_cli(
            "agent-hook", "check",
            "--claude-settings", str(self.claude),
            "--codex-hooks", str(self.codex),
        )
        self.assertEqual(code, 1)
        self.assertIn("[FAIL]", out)
        self.assertIn(expected, out)
        self.assertIn(actual, out)

    def test_check_reports_missing_script(self):
        self.script.unlink()
        code, out = run_cli(
            "agent-hook", "check",
            "--claude-settings", str(self.claude),
            "--codex-hooks", str(self.codex),
        )
        self.assertEqual(code, 1)
        self.assertIn("未找到钩子脚本", out)

    def test_check_reports_missing_registration(self):
        data = {"hooks": {"PostToolUse": [{"hooks": [{"type": "command", "command": "node other.js"}]}]}}
        self.claude.write_text(json.dumps(data), encoding="utf-8")
        code, out = run_cli(
            "agent-hook", "check",
            "--claude-settings", str(self.claude),
            "--codex-hooks", str(self.codex),
        )
        self.assertEqual(code, 1)
        self.assertIn("未注册", out)

    def test_check_ignores_registration_outside_post_tool_use(self):
        self.claude.unlink()
        write_config(self.claude, self.script, event="PreToolUse")
        code, out = run_cli(
            "agent-hook", "check",
            "--claude-settings", str(self.claude),
            "--codex-hooks", str(self.codex),
        )
        self.assertEqual(code, 1)
        self.assertIn("未注册", out)

    def test_check_skips_absent_config(self):
        self.codex.unlink()
        code, out = run_cli(
            "agent-hook", "check",
            "--claude-settings", str(self.claude),
            "--codex-hooks", str(self.codex),
        )
        self.assertEqual(code, 0)
        self.assertIn("[SKIP]", out)

    def test_check_reports_invalid_json(self):
        self.claude.write_text("{not json", encoding="utf-8")
        code, out = run_cli(
            "agent-hook", "check",
            "--claude-settings", str(self.claude),
            "--codex-hooks", str(self.codex),
        )
        self.assertEqual(code, 1)
        self.assertIn("无法解析", out)

    def test_check_accepts_unquoted_windows_style_command(self):
        self.claude.unlink()
        self.codex.unlink()
        write_config(self.claude, str(self.script), quote=False)
        code, out = run_cli(
            "agent-hook", "check",
            "--claude-settings", str(self.claude),
            "--codex-hooks", str(self.codex),
        )
        self.assertEqual(code, 0)
        self.assertIn("[OK]", out)


class AgentHookInstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home, self.claude, self.codex, self.hook_dir, self.script = make_env(self.root)

    def test_install_writes_copy_and_backs_up_old_content(self):
        self.script.write_text("// old hook\n", encoding="utf-8", newline="\n")
        config_before = self.claude.read_bytes()
        code, out = run_cli(
            "agent-hook", "install",
            "--dir", str(self.hook_dir),
            "--claude-settings", str(self.claude),
            "--codex-hooks", str(self.codex),
        )
        self.assertEqual(code, 0)
        self.assertEqual(self.script.read_bytes(), TEMPLATE.read_bytes())
        backups = sorted(self.hook_dir.glob("docgov-on-edit.js.bak-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "// old hook\n")
        self.assertEqual(self.claude.read_bytes(), config_before)
        self.assertIn("备份", out)
        check_code, _ = run_cli(
            "agent-hook", "check",
            "--claude-settings", str(self.claude),
            "--codex-hooks", str(self.codex),
        )
        self.assertEqual(check_code, 0)

    def test_install_leaves_identical_copy_untouched(self):
        before = self.script.stat().st_mtime_ns
        code, out = run_cli(
            "agent-hook", "install",
            "--dir", str(self.hook_dir),
            "--claude-settings", str(self.claude),
            "--codex-hooks", str(self.codex),
        )
        self.assertEqual(code, 0)
        self.assertEqual(self.script.stat().st_mtime_ns, before)
        self.assertEqual(list(self.hook_dir.glob("*.bak-*")), [])
        self.assertIn("一致", out)

    def test_install_infers_target_dir_from_registered_config(self):
        self.script.write_text("// old hook\n", encoding="utf-8", newline="\n")
        code, _ = run_cli(
            "agent-hook", "install",
            "--claude-settings", str(self.claude),
            "--codex-hooks", str(self.codex),
        )
        self.assertEqual(code, 0)
        self.assertEqual(self.script.read_bytes(), TEMPLATE.read_bytes())

    def test_install_falls_back_to_claude_hooks_dir(self):
        self.claude.unlink()
        self.codex.unlink()
        items, errors = agent_hook.install_hook(
            claude_settings=self.claude,
            codex_hooks=self.codex,
            home=self.root / "home",
        )
        self.assertEqual(errors, [])
        target = self.root / "home" / ".claude" / "hooks" / "docgov-on-edit.js"
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].script, target)
        self.assertEqual(target.read_bytes(), TEMPLATE.read_bytes())

    def test_install_creates_missing_target_dir(self):
        target_dir = self.root / "new-hooks"
        code, _ = run_cli(
            "agent-hook", "install",
            "--dir", str(target_dir),
            "--claude-settings", str(self.claude),
            "--codex-hooks", str(self.codex),
        )
        self.assertEqual(code, 0)
        self.assertTrue((target_dir / "docgov-on-edit.js").is_file())


class AgentHookRegisterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home, self.claude, self.codex, self.hook_dir, self.script = make_env(self.root)
        # 两个配置改为不含 docgov 条目，保留其他无关配置
        self.claude.write_text(
            json.dumps(
                {
                    "model": "example-model",
                    "hooks": {
                        "PreToolUse": [{"hooks": [{"type": "command", "command": "node pre.js"}]}],
                        "PostToolUse": [{"hooks": [{"type": "command", "command": "node other.js"}]}],
                    },
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        self.codex.write_text(json.dumps({"hooks": {}}), encoding="utf-8")

    def _install(self, *extra: str) -> tuple[int, str]:
        return run_cli(
            "agent-hook", "install",
            "--dir", str(self.hook_dir),
            "--claude-settings", str(self.claude),
            "--codex-hooks", str(self.codex),
            *extra,
        )

    def _post_tool_use_commands(self, path: Path) -> list[str]:
        data = json.loads(path.read_text(encoding="utf-8"))
        commands = []
        for group in data["hooks"]["PostToolUse"]:
            for entry in group["hooks"]:
                commands.append(entry["command"])
        return commands

    def test_register_adds_entry_to_both_configs_and_backs_up(self):
        claude_before = self.claude.read_bytes()
        codex_before = self.codex.read_bytes()
        code, out = self._install("--register")
        self.assertEqual(code, 0)
        claude_commands = self._post_tool_use_commands(self.claude)
        codex_commands = self._post_tool_use_commands(self.codex)
        self.assertTrue(any("docgov-on-edit.js" in item for item in claude_commands))
        self.assertTrue(any("docgov-on-edit.js" in item for item in codex_commands))
        # 原有配置与钩子保留
        claude_data = json.loads(self.claude.read_text(encoding="utf-8"))
        self.assertEqual(claude_data["model"], "example-model")
        self.assertTrue(any("other.js" in item for item in claude_commands))
        pre_commands = [
            entry["command"]
            for group in claude_data["hooks"]["PreToolUse"]
            for entry in group["hooks"]
        ]
        self.assertTrue(any("pre.js" in item for item in pre_commands))
        # 备份与回读
        claude_backups = sorted(self.claude.parent.glob("settings.json.bak-*"))
        codex_backups = sorted(self.codex.parent.glob("hooks.json.bak-*"))
        self.assertEqual(len(claude_backups), 1)
        self.assertEqual(len(codex_backups), 1)
        self.assertEqual(claude_backups[0].read_bytes(), claude_before)
        self.assertEqual(codex_backups[0].read_bytes(), codex_before)
        self.assertIn("已在 PostToolUse 注册", out)
        check_code, _ = run_cli(
            "agent-hook", "check",
            "--claude-settings", str(self.claude),
            "--codex-hooks", str(self.codex),
        )
        self.assertEqual(check_code, 0)

    def test_register_creates_missing_hooks_sections(self):
        self.claude.write_text("{}", encoding="utf-8")
        self.codex.write_text(json.dumps({"hooks": {}}), encoding="utf-8")
        code, _ = self._install("--register")
        self.assertEqual(code, 0)
        self.assertTrue(any("docgov-on-edit.js" in item for item in self._post_tool_use_commands(self.claude)))
        self.assertTrue(any("docgov-on-edit.js" in item for item in self._post_tool_use_commands(self.codex)))

    def test_register_is_idempotent(self):
        self.assertEqual(self._install("--register")[0], 0)
        backups_before = list(self.claude.parent.glob("*.bak-*"))
        code, out = self._install("--register")
        self.assertEqual(code, 0)
        self.assertEqual(list(self.claude.parent.glob("*.bak-*")), backups_before)
        self.assertEqual(
            sum("docgov-on-edit.js" in item for item in self._post_tool_use_commands(self.claude)),
            1,
        )
        self.assertEqual(
            sum("docgov-on-edit.js" in item for item in self._post_tool_use_commands(self.codex)),
            1,
        )
        self.assertIn("未改动", out)

    def test_register_skips_missing_config(self):
        self.codex.unlink()
        code, out = self._install("--register")
        self.assertEqual(code, 0)
        self.assertTrue(any("docgov-on-edit.js" in item for item in self._post_tool_use_commands(self.claude)))
        self.assertIn("[SKIP]", out)

    def test_register_leaves_invalid_json_untouched(self):
        self.claude.write_text("{bad json", encoding="utf-8")
        claude_before = self.claude.read_bytes()
        codex_before = self.codex.read_bytes()
        code, out = self._install("--register")
        self.assertEqual(code, 2)
        self.assertIn("无法解析", out)
        self.assertEqual(self.claude.read_bytes(), claude_before)
        self.assertEqual(self.codex.read_bytes(), codex_before)
        self.assertEqual(list(self.claude.parent.glob("*.bak-*")), [])

    def test_register_rejects_unsupported_structure(self):
        self.claude.write_text(
            json.dumps({"hooks": {"PostToolUse": "not-a-list"}}), encoding="utf-8"
        )
        claude_before = self.claude.read_bytes()
        code, out = self._install("--register")
        self.assertEqual(code, 2)
        self.assertIn("结构不支持", out)
        self.assertEqual(self.claude.read_bytes(), claude_before)


class AgentHookDshTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home, self.claude, self.codex, self.hook_dir, self.script = make_env(self.root)
        self.dsh_hooks = self.root / "dsh-hooks.json"
        self.dsh_hooks.write_text(
            json.dumps(
                {
                    "hooks": {
                        "PostToolUse": [
                            {"hooks": [{"type": "command", "command": "dsh-hook.cmd"}]}
                        ]
                    }
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    def _args(self):
        return (
            "--claude-settings", str(self.claude),
            "--codex-hooks", str(self.codex),
            "--dsh-hooks", str(self.dsh_hooks),
        )

    def test_check_reports_dsh_missing_registration(self):
        code, out = run_cli("agent-hook", "check", *self._args())
        self.assertEqual(code, 1)
        self.assertIn("DSH", out)
        self.assertIn("未注册", out)

    def test_register_adds_dsh_entry_and_backs_up(self):
        before = self.dsh_hooks.read_bytes()
        code, _ = run_cli(
            "agent-hook", "install",
            "--dir", str(self.hook_dir),
            "--register",
            *self._args(),
        )
        self.assertEqual(code, 0)
        data = json.loads(self.dsh_hooks.read_text(encoding="utf-8"))
        commands = [
            entry["command"]
            for group in data["hooks"]["PostToolUse"]
            for entry in group["hooks"]
        ]
        self.assertTrue(any("docgov-on-edit.js" in item for item in commands))
        self.assertTrue(any("dsh-hook.cmd" in item for item in commands))
        backups = sorted(self.dsh_hooks.parent.glob("dsh-hooks.json.bak-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), before)
        check_code, check_out = run_cli("agent-hook", "check", *self._args())
        self.assertEqual(check_code, 0)
        self.assertIn("DSH", check_out)


if __name__ == "__main__":
    unittest.main()
