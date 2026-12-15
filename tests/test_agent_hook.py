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


if __name__ == "__main__":
    unittest.main()
