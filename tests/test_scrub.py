# -*- coding: utf-8 -*-
"""脱敏扫描器自身的测试。

为什么要测检查器：检查器写错了会给出"干净"的假结论，比没有检查更危险。
这里两类断言同样重要——该抓到的必须抓到，不该抓的不能被误伤。
"""
from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("scrub_check", ROOT / "tools" / "scrub_check.py")
scrub = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(scrub)

BS = chr(92)  # 反斜杠，避免在源码里写成一串转义


def hits(sample: str) -> list[str]:
    return [label for label, pattern in scrub.PATTERNS if pattern.search(sample)]


class PatternTests(unittest.TestCase):
    def test_real_windows_paths_hit(self) -> None:
        self.assertTrue(hits(f"C:{BS}Users{BS}13975{BS}x"))
        self.assertTrue(hits(f"F:{BS}ai产出文件{BS}x"))
        self.assertTrue(hits(f"路径是 C:{BS}Users{BS}bob{BS}Documents"))
        self.assertTrue(hits(f"D:{BS}data{BS}a"))

    def test_source_escape_sequences_do_not_hit(self) -> None:
        # 源码里的 "services:\n" 与 "b:\n" 曾被当成路径误报
        self.assertEqual(hits(f"s:{BS}n  db:"), [])
        self.assertEqual(hits(f"b:{BS}nname"), [])
        self.assertEqual(hits(f"F:{BS}n"), [])

    def test_email_and_private_ip(self) -> None:
        self.assertTrue(hits("联系 someone@example.com"))
        self.assertTrue(hits("服务器 192.168.1.10"))
        self.assertEqual(hits("版本 v1.2.3"), [])

    def test_fake_key_not_flagged(self) -> None:
        self.assertEqual(hits("sk-test000000000000000000000000000000abc"), [])

    def test_real_looking_key_flagged(self) -> None:
        self.assertTrue(hits("sk-proj1234567890abcdefghijklmnop"))
        self.assertTrue(hits("ghp_" + "a" * 24))

    def test_activation_code_shape(self) -> None:
        self.assertTrue(hits("LIVIS-AAAA-BBBB-CCCC"))


class ScanTests(unittest.TestCase):
    def test_clean_tree(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.md").write_text("pure content\n", encoding="utf-8")
            found = []
            for path in scrub.iter_files(root):
                found.extend(scrub.scan_text(path.read_text(encoding="utf-8"),
                                             path.name, ["forbidden"]))
            self.assertEqual(found, [])

    def test_word_list_catches_project_terms(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "b.py").write_text("brand = 'acme-secret'\n", encoding="utf-8")
            found = []
            for path in scrub.iter_files(root):
                found.extend(scrub.scan_text(path.read_text(encoding="utf-8"),
                                             path.name, ["acme-secret"]))
            self.assertEqual(len(found), 1)
            self.assertIn("acme-secret", found[0])

    def test_line_numbers_reported(self) -> None:
        text = "line1\nline2\nC:" + BS + "Users" + BS + "x\n"
        found = scrub.scan_text(text, "f.txt", [])
        self.assertTrue(found)
        self.assertIn(":3", found[0])


if __name__ == "__main__":
    unittest.main()
