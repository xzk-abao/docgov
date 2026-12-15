import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from support import REPO, make_project, write

HOOK_TEMPLATE = REPO / "templates" / "project" / "git-hooks" / "pre-commit"


class PreCommitTest(unittest.TestCase):
    def test_template_is_fail_closed_and_thin(self):
        text = HOOK_TEMPLATE.read_text(encoding="utf-8")
        self.assertIn("找不到 python", text)
        self.assertIn("提交中止：找不到 python", text)
        self.assertNotIn("跳过项目体检：找不到 python", text)
        self.assertNotIn("上层未找到 contract.yaml + scripts/doc_health.py\" >&2\n    exit 0", text)
        # 注册的检查由 doc_health 统一执行，钩子不再硬编码项目脚本
        self.assertNotIn("gen-index.mjs", text)
        self.assertNotIn("check-links.mjs", text)

    def test_hook_runs_installed_health_check(self):
        shell = shutil.which("sh")
        git = shutil.which("git")
        if not shell or not git:
            self.skipTest("sh 或 git 不可用")
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        subprocess.run([git, "init", "-q"], cwd=str(root), check=True, capture_output=True)
        proc = subprocess.run(
            [shell, str(root / "scripts" / "git-hooks" / "pre-commit")],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("0 个检查运行失败", proc.stdout)

        (root / "README.md").unlink()
        proc = subprocess.run(
            [shell, str(root / "scripts" / "git-hooks" / "pre-commit")],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("提交中止", proc.stdout + proc.stderr)

    def test_hook_fails_closed_when_project_root_not_found(self):
        shell = shutil.which("sh")
        git = shutil.which("git")
        if not shell or not git:
            self.skipTest("sh 或 git 不可用")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = Path(tmp.name) / "plain"
        repo.mkdir()
        subprocess.run([git, "init", "-q"], cwd=str(repo), check=True, capture_output=True)
        write(repo, "file.txt", "x")
        proc = subprocess.run(
            [shell, str(HOOK_TEMPLATE)],
            cwd=str(repo),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("项目根识别失败", proc.stdout + proc.stderr)

    def test_skip_env_short_circuits_both_names(self):
        shell = shutil.which("sh")
        git = shutil.which("git")
        if not shell or not git:
            self.skipTest("sh 或 git 不可用")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = Path(tmp.name) / "plain"
        repo.mkdir()
        subprocess.run([git, "init", "-q"], cwd=str(repo), check=True, capture_output=True)
        for env_name in ("DOCGOV_SKIP", "FRESHNESS_SKIP"):
            env = os.environ.copy()
            env[env_name] = "1"
            proc = subprocess.run(
                [shell, str(HOOK_TEMPLATE)],
                cwd=str(repo),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
            self.assertEqual(proc.returncode, 0, env_name + ": " + proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()