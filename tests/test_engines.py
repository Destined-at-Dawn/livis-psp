# -*- coding: utf-8 -*-
"""解析引擎测试：DEX、AXML、APK 容器校验。"""
from __future__ import annotations

import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from psp.errors import PspError

PLUGIN_ROOT = Path(__file__).resolve().parent.parent / "plugins" / "apk-inspector"
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from apk_engine import apk as apk_mod, axml as axml_mod, dex as dex_mod  # noqa: E402

from tests import fixtures  # noqa: E402


class DexTests(unittest.TestCase):
    def setUp(self) -> None:
        data = fixtures.build_dex(fixtures.sample_classes(),
                                  extra_strings=["登录失败，请检查网络", "api/v2/login"])
        self.dex = dex_mod.parse(data, "classes.dex")

    def test_magic_and_version(self) -> None:
        self.assertEqual(self.dex.version, "035")
        self.assertTrue(self.dex.checksum)

    def test_strings_chinese_and_ascii(self) -> None:
        self.assertIn("登录失败，请检查网络", self.dex.strings)
        self.assertIn("api/v2/login", self.dex.strings)

    def test_classes_parsed(self) -> None:
        names = self.dex.class_names()
        self.assertIn("com.example.demo.LoginActivity", names)
        self.assertIn("com.example.demo.net.ApiClient", names)

    def test_super_class(self) -> None:
        target = next(c for c in self.dex.classes if c.name.endswith("LoginActivity"))
        self.assertEqual(target.super_name, "android.app.Activity")

    def test_methods_mapped_to_class(self) -> None:
        methods = {m.name for m in self.dex.methods_of("com.example.demo.LoginActivity")}
        self.assertIn("doLogin", methods)
        self.assertIn("parseToken", methods)

    def test_fields(self) -> None:
        fields = {f.name for f in self.dex.fields if f.class_name.endswith("LoginActivity")}
        self.assertIn("retryCount", fields)
        self.assertIn("sessionKey", fields)

    def test_invalid_magic_rejected(self) -> None:
        with self.assertRaises(PspError) as ctx:
            dex_mod.parse(b"not a dex file at all", "bad.dex")
        self.assertEqual(ctx.exception.code, "PSP-E010")

    def test_truncated_rejected(self) -> None:
        with self.assertRaises(PspError):
            dex_mod.parse(b"dex\n035\x00" + b"\x00" * 10)

    def test_descriptor_conversion(self) -> None:
        self.assertEqual(dex_mod.descriptor_to_class("Lcom/x/Y;"), "com.x.Y")
        self.assertEqual(dex_mod.descriptor_to_class("[[Lcom/x/Y;"), "com.x.Y[][]")


class AXmlTests(unittest.TestCase):
    def setUp(self) -> None:
        raw = fixtures.build_axml(
            "com.example.demo",
            version_name="2.3.1",
            version_code=20301,
            permissions=["android.permission.INTERNET", "android.permission.READ_PHONE_STATE"],
            activities=["com.example.demo.LoginActivity"],
            services=["com.example.demo.SyncService"],
        )
        self.manifest = axml_mod.parse(raw)

    def test_package(self) -> None:
        self.assertEqual(self.manifest["package"], "com.example.demo")

    def test_version_fields(self) -> None:
        self.assertEqual(self.manifest["versionName"], "2.3.1")
        self.assertEqual(self.manifest["versionCode"], 20301)

    def test_permissions(self) -> None:
        self.assertEqual(len(self.manifest["permissions"]), 2)
        self.assertIn("android.permission.INTERNET", self.manifest["permissions"])

    def test_components(self) -> None:
        self.assertIn("com.example.demo.LoginActivity", self.manifest["components"]["activity"])
        self.assertIn("com.example.demo.SyncService", self.manifest["components"]["service"])

    def test_application_attrs(self) -> None:
        self.assertEqual(self.manifest["application"].get("name"), "com.example.demo.App")
        self.assertEqual(self.manifest["application"].get("label"), "测试应用")

    def test_sdk(self) -> None:
        self.assertEqual(self.manifest["sdk"].get("minSdkVersion"), 24)
        self.assertEqual(self.manifest["sdk"].get("targetSdkVersion"), 34)

    def test_not_axml_rejected(self) -> None:
        with self.assertRaises(PspError):
            axml_mod.parse(b"<manifest/>")


class ApkContainerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_valid_apk(self) -> None:
        path = fixtures.sample_apk(self.root / "ok.apk")
        with apk_mod.Apk(path) as apk:
            self.assertEqual(apk.dex_names(), ["classes.dex"])
            self.assertTrue(apk.has("AndroidManifest.xml"))

    def test_multi_dex_ordering(self) -> None:
        path = fixtures.sample_apk(self.root / "multi.apk", multi_dex=True)
        with apk_mod.Apk(path) as apk:
            self.assertEqual(apk.dex_names(), ["classes.dex", "classes2.dex"])

    def test_zip_slip_rejected(self) -> None:
        path = self.root / "evil.apk"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("AndroidManifest.xml", fixtures.build_axml("com.x"))
            archive.writestr("classes.dex", fixtures.build_dex([]))
            archive.writestr("../../escape.txt", b"x")
        with self.assertRaises(PspError) as ctx:
            apk_mod.Apk(path)
        self.assertEqual(ctx.exception.code, "PSP-E010")

    def test_missing_manifest_rejected(self) -> None:
        path = self.root / "nomanifest.apk"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("classes.dex", fixtures.build_dex([]))
        with self.assertRaises(PspError):
            apk_mod.Apk(path)

    def test_missing_dex_rejected(self) -> None:
        path = self.root / "nodex.apk"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("AndroidManifest.xml", fixtures.build_axml("com.x"))
        with self.assertRaises(PspError):
            apk_mod.Apk(path)

    def test_not_zip_rejected(self) -> None:
        path = self.root / "plain.apk"
        path.write_bytes(b"this is not a zip")
        with self.assertRaises(PspError) as ctx:
            apk_mod.Apk(path)
        self.assertEqual(ctx.exception.code, "PSP-E010")

    def test_empty_file_rejected(self) -> None:
        path = self.root / "empty.apk"
        path.write_bytes(b"")
        with self.assertRaises(PspError):
            apk_mod.Apk(path)


if __name__ == "__main__":
    unittest.main()
