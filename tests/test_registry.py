# -*- coding: utf-8 -*-
"""注册表测试：安装、启停、能力发现、升级保留、卸载保留目录。"""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from psp.errors import PspError
from psp.registry import Registry

SOURCE = Path(__file__).resolve().parent.parent / "plugins" / "apk-inspector"


class RegistryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "psp-home"
        self.registry = Registry(self.home)

    def test_install_copies_and_registers(self) -> None:
        result = self.registry.install(SOURCE)
        self.assertEqual(result["action"], "installed")
        self.assertEqual(result["id"], "org.livis.apk-inspector")
        self.assertTrue((self.home / "plugins" / "org.livis.apk-inspector" / "plugin.json").is_file())
        self.assertTrue((self.home / "registry.json").is_file())

    def test_reinstall_same_version_is_idempotent(self) -> None:
        self.registry.install(SOURCE)
        again = self.registry.install(SOURCE)
        self.assertEqual(again["action"], "already")

    def test_capability_discovery(self) -> None:
        self.registry.install(SOURCE)
        caps = self.registry.capabilities()
        names = {row["capability"] for row in caps}
        self.assertIn("apk.search", names)
        self.assertIn("apk.inspect", names)
        row = next(r for r in caps if r["capability"] == "apk.search")
        self.assertEqual(row["plugin"], "org.livis.apk-inspector")

    def test_disable_hides_from_resolve(self) -> None:
        self.registry.install(SOURCE)
        self.assertIsNotNone(self.registry.resolve("apk.search"))
        self.registry.set_enabled("org.livis.apk-inspector", False)
        self.assertIsNone(self.registry.resolve("apk.search"))
        self.assertEqual([r for r in self.registry.capabilities() if r["capability"] == "apk.search"], [])
        self.registry.set_enabled("org.livis.apk-inspector", True)
        self.assertIsNotNone(self.registry.resolve("apk.search"))

    def test_uninstall_keeps_directory(self) -> None:
        self.registry.install(SOURCE)
        result = self.registry.uninstall("org.livis.apk-inspector")
        self.assertTrue(result["removed"])
        self.assertTrue(result["kept_at"], "卸载后应保留目录用于排障")
        self.assertTrue(Path(result["kept_at"]).is_dir())
        self.assertIsNone(self.registry.get("org.livis.apk-inspector"))

    def test_uninstall_unknown_raises(self) -> None:
        with self.assertRaises(PspError) as ctx:
            self.registry.uninstall("org.livis.nope")
        self.assertEqual(ctx.exception.code, "PSP-E004")

    def test_upgrade_keeps_previous_copy(self) -> None:
        self.registry.install(SOURCE)
        staged = Path(self.tmp.name) / "v2"
        shutil.copytree(SOURCE, staged)
        manifest = json.loads((staged / "plugin.json").read_text(encoding="utf-8"))
        manifest["version"] = "0.1.1"
        (staged / "plugin.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")

        result = self.registry.install(staged)
        self.assertEqual(result["action"], "upgraded")
        self.assertEqual(result["version"], "0.1.1")
        previous = [p for p in (self.home / "plugins").iterdir() if p.name.startswith(".previous-")]
        self.assertEqual(len(previous), 1, "升级必须保留上一版目录")

    def test_health_reports_missing_engines(self) -> None:
        self.registry.install(SOURCE)
        report = self.registry.health("org.livis.apk-inspector")
        self.assertTrue(report["platform_ok"])
        self.assertIn("jadx", report["missing_engines"])

    def test_registry_survives_reload(self) -> None:
        self.registry.install(SOURCE)
        again = Registry(self.home)
        self.assertIsNotNone(again.get("org.livis.apk-inspector"))

    def test_corrupt_registry_rejected(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / "registry.json").write_text("{not json", encoding="utf-8")
        with self.assertRaises(PspError) as ctx:
            Registry(self.home)
        self.assertEqual(ctx.exception.code, "PSP-E012")


if __name__ == "__main__":
    unittest.main()
