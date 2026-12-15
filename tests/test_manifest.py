import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from support import REPO, make_project, run_health, write

from docgov.cli import audit_repo, init_repo
from docgov.manifest import (
    MANIFEST_REL,
    apply_sync,
    build_manifest,
    doctor,
    load_manifest,
    managed_sources,
    plan_sync,
    sha256_file,
)


def _copy_repo() -> tuple[tempfile.TemporaryDirectory, Path]:
    tmp = tempfile.TemporaryDirectory()
    target = Path(tmp.name) / "toolrepo"
    shutil.copytree(
        REPO,
        target,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".git"),
    )
    return tmp, target


class ManifestTest(unittest.TestCase):
    def test_init_writes_complete_v2_manifest(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        manifest, error = load_manifest(root)
        self.assertIsNone(error)
        self.assertEqual(manifest["schema_version"], 2)
        self.assertEqual(manifest["tool"], "docgov")
        self.assertTrue(manifest["version"])
        self.assertIn("upstream_commit", manifest)
        self.assertIn("upstream_dirty", manifest)
        mapping = managed_sources()
        self.assertEqual(set(manifest["files"]), set(mapping))
        for rel, source in mapping.items():
            self.assertEqual(manifest["files"][rel]["sha256"], sha256_file(source))
            self.assertEqual(manifest["files"][rel]["sha256"], sha256_file(root / rel))
        self.assertEqual(manifest["files"]["scripts/git-hooks/pre-commit"]["mode"], "0755")
        self.assertEqual(manifest["files"]["scripts/doc_health.py"]["mode"], "0755")
        self.assertEqual(manifest["files"]["scripts/docgov_hook.py"]["mode"], "0755")

    def test_doctor_clean_then_reports_managed_drift(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        errors, warnings, info = doctor(root)
        self.assertEqual(errors, [])
        self.assertEqual(info["checks_enabled"], 4)
        self.assertIsInstance(info["upstream_dirty"], bool)

        write(root, "scripts/doc_health.py", "# 被本地改写\n")
        errors, _, _ = doctor(root)
        self.assertTrue(any("scripts/doc_health.py" in item and "不一致" in item for item in errors))
        proc = subprocess.run(
            [sys.executable, str(REPO / "docgov.py"), "doctor", str(root)],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("scripts/doc_health.py", proc.stdout)

    def test_sync_check_detects_drift_and_conflicts_without_writing(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        plan = plan_sync(root)
        self.assertFalse(plan.has_changes)

        write(root, "scripts/doc_health.py", "# local hack\n")
        before = (root / "scripts" / "doc_health.py").read_bytes()
        plan = plan_sync(root)
        self.assertEqual(plan.exit_code, 1)
        conflict = [item for item in plan.plans if item.action == "locally-modified"]
        self.assertEqual([item.rel for item in conflict], ["scripts/doc_health.py"])
        self.assertIn("-" + "# local hack", conflict[0].diff.replace("-# local hack", "-# local hack") or "")
        # apply_sync 在存在冲突时不写任何文件
        result = apply_sync(plan)
        self.assertEqual(result.written, [])
        self.assertEqual((root / "scripts" / "doc_health.py").read_bytes(), before)

    def test_sync_updates_untouched_managed_files_from_newer_tool(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        repo_tmp, repo = _copy_repo()
        self.addCleanup(repo_tmp.cleanup)
        marker = "# newer base\n"
        target = repo / "docgov" / "paths.py"
        target.write_text(target.read_text(encoding="utf-8") + marker, encoding="utf-8")

        plan = plan_sync(root, repo=repo)
        self.assertEqual(plan.exit_code, 1)
        actions = {item.rel: item.action for item in plan.plans}
        self.assertEqual(actions["scripts/docgov/paths.py"], "update")
        self.assertEqual(plan.conflicts, [])
        result = apply_sync(plan, repo=repo)
        self.assertEqual(result.exit_code, 0)
        self.assertIn("scripts/docgov/paths.py", result.written)
        self.assertIn(marker, (root / "scripts" / "docgov" / "paths.py").read_text(encoding="utf-8"))
        manifest, _ = load_manifest(root)
        self.assertEqual(
            manifest["files"]["scripts/docgov/paths.py"]["sha256"],
            sha256_file(root / "scripts" / "docgov" / "paths.py"),
        )
        self.assertEqual(plan_sync(root, repo=repo).exit_code, 0)

    def test_sync_creates_managed_file_missing_from_old_manifest(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        target = root / "scripts" / "docgov" / "gitutil.py"
        target.unlink()
        manifest, error = load_manifest(root)
        self.assertIsNone(error)
        manifest["files"].pop("scripts/docgov/gitutil.py")
        (root / MANIFEST_REL).write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

        plan = plan_sync(root)
        actions = {item.rel: item.action for item in plan.plans}
        self.assertEqual(actions["scripts/docgov/gitutil.py"], "create")
        self.assertEqual(plan.conflicts, [])
        result = apply_sync(plan)
        self.assertEqual(result.exit_code, 0)
        self.assertTrue(target.is_file())
        self.assertEqual(plan_sync(root).exit_code, 0)

    def test_sync_force_overwrites_managed_but_never_unmanaged(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        write(root, "scripts/doc_health.py", "# local hack\n")
        write(root, "scripts/local/mine.py", "print('mine')\n")
        plan = plan_sync(root, force=True)
        self.assertEqual(plan.conflicts, [])
        result = apply_sync(plan)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(
            sha256_file(root / "scripts" / "doc_health.py"),
            sha256_file(REPO / "templates" / "project" / "doc_health.py"),
        )
        self.assertTrue((root / "scripts" / "local" / "mine.py").is_file())
        self.assertEqual(
            (root / "scripts" / "local" / "mine.py").read_text(encoding="utf-8"), "print('mine')\n"
        )

    def test_sync_check_exit_codes_via_cli(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        runner = [sys.executable, str(REPO / "docgov.py")]
        proc = subprocess.run(runner + ["sync", str(root), "--check"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        write(root, "scripts/check_contract.py", "# edited\n")
        proc = subprocess.run(runner + ["sync", str(root), "--check"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("CONFLICT", proc.stdout)
        proc = subprocess.run(runner + ["sync", str(root)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("未写入任何文件", proc.stdout)
        proc = subprocess.run(runner + ["sync", str(root), "--force"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        proc = subprocess.run(runner + ["sync", str(root), "--check"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 0)

    def test_sync_check_and_force_are_mutually_exclusive(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        proc = subprocess.run(
            [sys.executable, str(REPO / "docgov.py"), "sync", str(root), "--check", "--force"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("not allowed with", proc.stderr)

    def test_doctor_surfaces_check_description(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        contract = root / "contract.yaml"
        text = contract.read_text(encoding="utf-8").replace(
            "  - id: contract\n    name: 项目契约",
            "  - id: contract\n    name: 项目契约\n    description: 入口与契约检查",
        )
        contract.write_text(text, encoding="utf-8")
        errors, warnings, info = doctor(root)
        self.assertEqual(errors, [])
        self.assertTrue(any("入口与契约检查" in item for item in info["checks"]))

    def test_init_refuses_conflicting_managed_file_without_force(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "proj"
        write(root, "scripts/doc_health.py", "# existing custom\n")
        result = init_repo(root, install_hooks=False)
        self.assertEqual(result.exit_code, 1)
        self.assertTrue(any("scripts/doc_health.py" in item for item in result.errors))
        self.assertFalse((root / MANIFEST_REL).exists())
        self.assertEqual((root / "scripts" / "doc_health.py").read_text(encoding="utf-8"), "# existing custom\n")

        result = init_repo(root, install_hooks=False, force=True)
        self.assertEqual(result.exit_code, 0)
        self.assertIn("scripts/doc_health.py", result.overwritten)
        self.assertTrue((root / MANIFEST_REL).is_file())
        self.assertEqual(run_health(root).returncode, 0)

    def test_init_existing_project_does_not_add_gitignore(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "existing"
        write(root, "keep.txt", "x")
        result = init_repo(root, install_hooks=False)
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertFalse((root / ".gitignore").exists())

        fresh = Path(tmp.name) / "brandnew"
        result = init_repo(fresh, install_hooks=False)
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertTrue((fresh / ".gitignore").is_file())

    def test_init_no_docs_contract_stays_valid(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "proj"
        result = init_repo(root, install_hooks=False, include_docs=False)
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertFalse((root / "docs").exists())
        self.assertNotIn("  - docs\n", (root / "contract.yaml").read_text(encoding="utf-8"))
        proc = run_health(root)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("0 个检查运行失败", proc.stdout)

    def test_init_non_git_root_without_git_subrepos_has_no_hook_warning(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "proj"
        (root / "plain_subdir").mkdir(parents=True)
        result = init_repo(root, install_hooks=True)
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertFalse(any("pre-commit" in item for item in result.warnings))

    @unittest.skipUnless(shutil.which("git"), "git not installed")
    def test_init_non_git_root_with_git_subrepo_warns_then_hooks(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "proj"
        subrepo = root / "sub"
        subrepo.mkdir(parents=True)
        subprocess.run(["git", "init", str(subrepo)], check=True, capture_output=True)

        result = init_repo(root, install_hooks=True)
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertTrue(any("git 子仓" in item and "pre-commit" in item for item in result.warnings))

        result = init_repo(root, install_hooks=True, subrepo_hooks=True)
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertIn("sub", result.subrepo_hooks_configured)
        self.assertFalse(any("未挂 pre-commit" in item for item in result.warnings))

    def test_audit_reports_coverage_and_unregistered_local_script(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        write(root, "scripts/local/orphan.py", "print('x')\n")
        readme = root / "scripts" / "README.md"
        readme.write_text(readme.read_text(encoding="utf-8") + "\n| `orphan.py` | 示例 | - |\n", encoding="utf-8")
        result = audit_repo(root)
        self.assertEqual(result.errors, [])
        self.assertEqual(len(result.coverage), 4)
        self.assertEqual(result.missing_checks, [])
        self.assertTrue(any("scripts/local/orphan.py" in w for w in result.warnings))
        proc = subprocess.run(
            [sys.executable, str(REPO / "docgov.py"), "audit", str(root), "--json"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, proc.stdout)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(len(data["coverage"]["installed"]), 4)

    def test_audit_ignores_date_placeholder_inside_code(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        readme = root / "README.md"
        readme.write_text(
            readme.read_text(encoding="utf-8") + "\n示例格式：`YYYY-MM-DD`\n",
            encoding="utf-8",
        )
        result = audit_repo(root)
        self.assertFalse(any("YYYY-MM-DD" in item for item in result.warnings))

    def test_check_strict_escalates_config_warning(self):
        tmp, root = make_project()
        self.addCleanup(tmp.cleanup)
        contract = root / "contract.yaml"
        contract.write_text(
            contract.read_text(encoding="utf-8") + "\nfreshness_days_typ: 90\n",
            encoding="utf-8",
        )
        proc = subprocess.run(
            [sys.executable, str(REPO / "docgov.py"), "check", str(root), "--strict"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("freshness_days_typ", proc.stdout)


if __name__ == "__main__":
    unittest.main()