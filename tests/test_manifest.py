# -*- coding: utf-8 -*-
"""清单校验测试：合法样本、各类违规、兼容性检查。"""
from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from psp.errors import PspError
from psp.manifest import check_compat, load, validate

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "apk-inspector"


def sample() -> dict:
    return json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))


class ManifestTests(unittest.TestCase):
    def test_repo_sample_is_valid(self) -> None:
        errors, warnings = validate(sample())
        self.assertEqual(errors, [], f"仓库内示例插件应通过校验：{errors}")
        self.assertIsInstance(warnings, list)

    def test_load_from_disk(self) -> None:
        plugin = load(PLUGIN)
        self.assertEqual(plugin.id, "org.livis.apk-inspector")
        self.assertIn("apk.search", [c["name"] for c in plugin.capabilities])

    def test_bad_id(self) -> None:
        raw = sample()
        raw["id"] = "Apk_Inspector"
        errors, _ = validate(raw)
        self.assertTrue(any("id" in e for e in errors), errors)

    def test_id_requires_dot(self) -> None:
        raw = sample()
        raw["id"] = "livis"
        errors, _ = validate(raw)
        self.assertTrue(errors)

    def test_bad_version(self) -> None:
        raw = sample()
        raw["version"] = "1.0"
        errors, _ = validate(raw)
        self.assertTrue(any("version" in e for e in errors))

    def test_unsupported_api(self) -> None:
        raw = sample()
        raw["apiVersion"] = "psp/v2"
        errors, _ = validate(raw)
        self.assertTrue(any("apiVersion" in e for e in errors))

    def test_missing_license(self) -> None:
        raw = sample()
        raw["source"] = {"repo": "https://example.com/x", "commit": "abc"}
        errors, _ = validate(raw)
        self.assertTrue(any("license" in e for e in errors))

    def test_no_provenance(self) -> None:
        raw = sample()
        raw["provenance"] = []
        errors, _ = validate(raw)
        self.assertTrue(any("provenance" in e for e in errors))

    def test_source_reuse_needs_commit(self) -> None:
        raw = sample()
        raw["provenance"] = [{"engine": "x", "mode": "source-reuse", "repo": "https://github.com/a/b",
                              "license": "MIT"}]
        errors, _ = validate(raw)
        self.assertTrue(any("commit" in e for e in errors), errors)

    def test_unknown_permission_key(self) -> None:
        raw = sample()
        raw["permissions"]["camera"] = True
        errors, _ = validate(raw)
        self.assertTrue(any("未知键" in e for e in errors), errors)

    def test_network_capability_requires_permission(self) -> None:
        raw = sample()
        raw["permissions"]["network"] = False
        raw["capabilities"][0]["requires"] = {"network": True}
        errors, _ = validate(raw)
        self.assertTrue(any("联网" in e for e in errors), errors)

    def test_capability_needs_schemas(self) -> None:
        raw = sample()
        del raw["capabilities"][0]["inputSchema"]
        errors, _ = validate(raw)
        self.assertTrue(any("inputSchema" in e for e in errors))

    def test_duplicate_capability(self) -> None:
        raw = sample()
        raw["capabilities"].append(copy.deepcopy(raw["capabilities"][0]))
        errors, _ = validate(raw)
        self.assertTrue(any("重名" in e for e in errors), errors)

    def test_external_cli_requires_argv_list(self) -> None:
        raw = sample()
        raw["runtime"] = {"type": "external-cli", "command": "jadx", "argv": "jadx --foo"}
        errors, _ = validate(raw)
        self.assertTrue(any("argv" in e for e in errors), errors)

    def test_non_strict_downgrades(self) -> None:
        raw = sample()
        raw["id"] = "BAD"
        errors, warnings = validate(raw, strict=False)
        self.assertEqual(errors, [])
        self.assertTrue(any("降级" in w for w in warnings))

    def test_missing_manifest_file(self) -> None:
        with self.assertRaises(PspError) as ctx:
            load(Path(__file__).resolve().parent)
        self.assertEqual(ctx.exception.code, "PSP-E001")

    def test_compat_rejects_other_major(self) -> None:
        plugin = load(PLUGIN)
        plugin.raw["apiVersion"] = "psp/v2"
        with self.assertRaises(PspError) as ctx:
            check_compat(plugin, "psp/v1")
        self.assertEqual(ctx.exception.code, "PSP-E003")

    def test_missing_engines_reported(self) -> None:
        plugin = load(PLUGIN)
        # 本机未安装 jadx / apktool，应如实报告缺失而不是假装可用
        self.assertIn("jadx", plugin.missing_engines())


if __name__ == "__main__":
    unittest.main()
