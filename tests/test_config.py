import tempfile
import unittest
from pathlib import Path

from support import REPO

from docgov.config import parse_contract


class ConfigTest(unittest.TestCase):
    def _parse(self, text: str):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "contract.yaml"
        path.write_text(text, encoding="utf-8")
        return parse_contract(path)

    def test_skeleton_registry_has_four_builtin_checks(self):
        contract = parse_contract(REPO / "templates" / "skeleton" / "contract.yaml.example")
        self.assertEqual(contract.errors, [])
        self.assertEqual(contract.warnings, [])
        self.assertTrue(contract.saw_checks_key)
        ids = [item.check_id for item in contract.checks]
        self.assertEqual(ids, ["contract", "workspace", "freshness", "links"])
        self.assertTrue(all(item.runtime == "builtin" for item in contract.checks))
        self.assertEqual([item.path for item in contract.checks], ids)
        self.assertEqual(contract.list_value("scan_dirs"), ["docs", "scripts"])
        self.assertEqual(contract.scalar("freshness_days"), 90)
        self.assertIs(contract.scalar("link_anchors"), False)

    def test_check_args_inline_and_block(self):
        contract = self._parse(
            "link_include: [README.md]\n"
            "checks:\n"
            "  - id: a\n"
            "    name: 检查A\n"
            "    runtime: python\n"
            "    path: scripts/local/a.py\n"
            "    args: [--strict, \"x y\"]\n"
            "    timeout: 30\n"
            "  - id: b\n"
            "    runtime: node\n"
            "    path: docs/tools/b.mjs\n"
            "    args:\n"
            "      - --check\n"
            "      - --json\n"
            "    enabled: false\n"
        )
        self.assertEqual(contract.errors, [])
        a, b = contract.checks
        self.assertEqual(a.args, ["--strict", "x y"])
        self.assertEqual(a.timeout, 30)
        self.assertEqual(a.label, "检查A")
        self.assertEqual(b.args, ["--check", "--json"])
        self.assertFalse(b.enabled)
        self.assertEqual([item.check_id for item in contract.enabled_checks()], ["a"])

    def test_includes_and_comments_ignored(self):
        contract = self._parse(
            "# 顶格注释\n"
            "freshness_include:\n"
            "  - docs   # 行尾注释\n"
            "  - README.md\n"
            "link_anchors: true\n"
            "\n"
            "checks:\n"
            "  - id: links\n"
            "    # 检查内注释\n"
            "    runtime: builtin\n"
            "    path: links\n"
        )
        self.assertEqual(contract.errors, [])
        self.assertEqual(contract.list_value("freshness_include"), ["docs", "README.md"])
        self.assertIs(contract.scalar("link_anchors"), True)
        self.assertEqual(len(contract.checks), 1)

    def test_invalid_runtime_and_missing_fields_error(self):
        contract = self._parse(
            "checks:\n"
            "  - id: x\n"
            "    runtime: shell\n"
            "    path: run.sh\n"
            "  - id: y\n"
            "    runtime: builtin\n"
        )
        self.assertTrue(any("runtime 非法" in item for item in contract.errors))
        self.assertTrue(any("必须同时有 id、runtime、path" in item for item in contract.errors))

    def test_scalar_type_errors(self):
        contract = self._parse("freshness_days: abc\nlink_anchors: maybe\nroot_allow: nope\n")
        joined = "\n".join(contract.errors)
        self.assertIn("freshness_days 必须是整数", joined)
        self.assertIn("link_anchors 必须是 true/false", joined)
        self.assertIn("root_allow 必须是列表", joined)

    def test_unknown_top_level_key_warns_and_is_ignored(self):
        contract = self._parse("freshness_days_typ: 90\n")
        self.assertEqual(contract.errors, [])
        self.assertTrue(any("未知配置项" in item and "freshness_days_typ" in item for item in contract.warnings))
        self.assertNotIn("freshness_days_typ", contract.values)


if __name__ == "__main__":
    unittest.main()