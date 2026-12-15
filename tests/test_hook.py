import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from support import REPO, make_project, write

from docgov.hook import (
    DEFAULT_DEBOUNCE,
    extract_changed_paths,
    find_project_root,
    run_hook,
)


class HookPayloadTest(unittest.TestCase):
    def test_extracts_claude_file_path(self):
        payload = {
            "hook_event_name": "PostToolUse",
            "tool_name": "Edit",
            "tool_input": {"file_path": "D:/proj/docs/a.md"},
            "cwd": "D:/proj",
        }
        self.assertEqual(extract_changed_paths(payload), ["D:/proj/docs/a.md"])

    def test_extracts_codex_apply_patch_paths(self):
        payload = {
            "tool_name": "apply_patch",
            "tool_input": {
                "patch": (
                    "*** Begin Patch\n"
                    "*** Update File: docs/a.md\n"
                    "@@\n"
                    "-old\n"
                    "+new\n"
                    "*** Add File: docs/b.md\n"
                    "+new\n"
                    "*** Move to: docs/c.md\n"
                    "*** End Patch\n"
                )
            },
        }
        self.assertEqual(
            extract_changed_paths(payload),
            ["docs/a.md", "docs/b.md", "docs/c.md"],
        )

    def test_extracts_dsh_apply_patch_input(self):
        payload = {
            "hook_event_name": "PostToolUse",
            "tool_name": "apply_patch",
            "tool_input": {
                "input": (
                    "*** Begin Patch\n"
                    "*** Update File: docs/a.md\n"
                    "@@\n"
                    "-old\n"
                    "+new\n"
                    "*** End Patch\n"
                )
            },
        }
        self.assertEqual(extract_changed_paths(payload), ["docs/a.md"])

    def test_extracts_generic_files_list(self):
        self.assertEqual(
            extract_changed_paths({"files": ["docs/a.md", "docs/b.md"]}),
            ["docs/a.md", "docs/b.md"],
        )

    def test_empty_payload_has_no_paths(self):
        self.assertEqual(extract_changed_paths({}), [])
        self.assertEqual(extract_changed_paths({"tool_input": {}}), [])


class HookRootTest(unittest.TestCase):
    def test_finds_root_walk_up(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        nested = root / "docs" / "deep"
        nested.mkdir(parents=True)
        self.assertEqual(find_project_root(nested), root.resolve())

    def test_returns_none_outside_project(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.assertIsNone(find_project_root(Path(tmp.name)))


class HookRunTest(unittest.TestCase):
    def test_clean_project_passes_silently(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        state = Path(tmp.name) / "state"
        result = run_hook(root, {}, debounce=0, state_dir=state)
        self.assertFalse(result.skipped)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.report.exit_code, 0)

    def test_broken_link_returns_hook_failure(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        write(root, "docs/broken.md", "[missing](no-such-file.md)\n")
        state = Path(tmp.name) / "state"
        result = run_hook(root, {}, debounce=0, state_dir=state)
        self.assertFalse(result.skipped)
        self.assertEqual(result.exit_code, 2)
        self.assertGreater(result.report.exit_code, 0)

    def test_debounce_skips_second_run(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        state = Path(tmp.name) / "state"
        first = run_hook(root, {}, debounce=DEFAULT_DEBOUNCE, state_dir=state)
        second = run_hook(root, {}, debounce=DEFAULT_DEBOUNCE, state_dir=state)
        self.assertFalse(first.skipped)
        self.assertTrue(second.skipped)
        self.assertEqual(second.exit_code, 0)

    def test_full_bypasses_debounce(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        state = Path(tmp.name) / "state"
        run_hook(root, {}, debounce=DEFAULT_DEBOUNCE, state_dir=state)
        forced = run_hook(root, {}, debounce=0, state_dir=state)
        self.assertFalse(forced.skipped)

    def test_missing_root_is_silent(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        result = run_hook(None, {"cwd": tmp.name}, debounce=0, state_dir=Path(tmp.name) / "state")
        self.assertTrue(result.skipped)
        self.assertEqual(result.exit_code, 0)


@unittest.skipUnless(shutil.which("node"), "node 不可用")
class AgentWrapperTest(unittest.TestCase):
    def test_agent_neutral_wrapper_forwards_codex_patch_payload(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        write(root, "docs/broken.md", "[missing](no-such-file.md)\n")
        payload = json.dumps(
            {
                "hook_event_name": "PostToolUse",
                "tool_name": "apply_patch",
                "tool_input": {
                    "patch": "*** Begin Patch\n*** Update File: docs/broken.md\n@@\n-a\n+b\n*** End Patch\n"
                },
                "cwd": str(root),
            }
        )
        proc = subprocess.run(
            [shutil.which("node"), str(REPO / "templates" / "agent" / "docgov-on-edit.js")],
            cwd=str(root),
            input=payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("自动体检未通过", proc.stderr)

    def test_agent_neutral_wrapper_skips_unknown_tool(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        payload = json.dumps({"tool_name": "Read", "tool_input": {"file_path": str(root / "README.md")}})
        proc = subprocess.run(
            [shutil.which("node"), str(REPO / "templates" / "agent" / "docgov-on-edit.js")],
            cwd=str(root),
            input=payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stderr, "")


class HookCliTest(unittest.TestCase):
    def test_cli_hook_fails_on_broken_link(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        write(root, "docs/broken.md", "[missing](no-such-file.md)\n")
        proc = subprocess.run(
            [sys.executable, str(REPO / "docgov.py"), "hook", str(root), "--full"],
            cwd=str(root),
            input="",
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("自动体检未通过", proc.stderr)

    def test_cli_hook_accepts_stdin_payload(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        payload = json.dumps(
            {"tool_name": "Edit", "tool_input": {"file_path": str(root / "README.md")}}
        )
        proc = subprocess.run(
            [sys.executable, str(REPO / "docgov.py"), "hook", str(root), "--full"],
            cwd=str(root),
            input=payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
