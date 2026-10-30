# -*- coding: utf-8 -*-
"""脚手架测试。

全部离线：网络层只测 URL 解析与纯函数探测，Audit 对象手工构造，
不依赖 GitHub 可达性，避免测试因网络波动而假失败。
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from psp import github, scaffold
from psp.errors import PspError
from psp.manifest import load


def make_audit(**over) -> github.Audit:
    audit = github.Audit(owner="acme", repo="tool")
    audit.meta = {
        "html_url": "https://github.com/acme/tool",
        "license": {"spdx_id": "MIT"},
        "stargazers_count": 1234,
        "language": "Python",
        "default_branch": "main",
        "pushed_at": "2026-10-01T00:00:00Z",
        "archived": False,
        "owner": {"login": "acme"},
    }
    audit.files = ["README.md", "pyproject.toml"]
    audit.readme = "# tool\n\n- 转换 PDF\n- 提取图片\n"
    audit.manifests = {"pyproject.toml": '[project.scripts]\ntool-cli = "tool.cli:main"\n'}
    audit.findings = [github.Finding("cli", "pip 安装后可用命令 `tool-cli`",
                                     "pyproject.toml: [project.scripts] tool-cli",
                                     command="tool-cli")]
    for key, value in over.items():
        setattr(audit, key, value)
    return audit


class UrlTests(unittest.TestCase):
    def test_full_url(self) -> None:
        self.assertEqual(github.parse_repo_url("https://github.com/microsoft/markitdown"),
                         ("microsoft", "markitdown", ""))

    def test_trailing_slash_and_git(self) -> None:
        self.assertEqual(github.parse_repo_url("https://github.com/acme/tool.git/"),
                         ("acme", "tool", ""))

    def test_tree_ref(self) -> None:
        self.assertEqual(github.parse_repo_url("https://github.com/acme/tool/tree/dev"),
                         ("acme", "tool", "dev"))

    def test_no_scheme(self) -> None:
        self.assertEqual(github.parse_repo_url("github.com/acme/tool"), ("acme", "tool", ""))

    def test_rejects_non_github(self) -> None:
        with self.assertRaises(PspError):
            github.parse_repo_url("https://gitlab.com/acme/tool")

    def test_rejects_garbage(self) -> None:
        with self.assertRaises(PspError):
            github.parse_repo_url("我刚才看到一个很好用的工具")


class DetectTests(unittest.TestCase):
    def test_pyproject_scripts(self) -> None:
        findings = github.detect_entries(
            {"pyproject.toml": '[project]\nname="x"\n\n[project.scripts]\nx="x.cli:main"\ny="x.y:run"\n'},
            ["pyproject.toml"], "x")
        self.assertEqual([f.command for f in findings], ["x", "y"])
        self.assertTrue(all(f.kind == "cli" for f in findings))

    def test_poetry_scripts(self) -> None:
        findings = github.detect_entries(
            {"pyproject.toml": '[tool.poetry.scripts]\npoet = "p:main"\n'}, ["pyproject.toml"], "p")
        self.assertEqual([f.command for f in findings], ["poet"])

    def test_package_json_bin_dict(self) -> None:
        findings = github.detect_entries(
            {"package.json": json.dumps({"bin": {"mytool": "bin/cli.js"}})}, ["package.json"], "r")
        self.assertEqual(findings[0].command, "mytool")

    def test_cargo_bin(self) -> None:
        findings = github.detect_entries(
            {"Cargo.toml": '[[bin]]\nname = "fasttool"\npath = "src/main.rs"\n'}, ["Cargo.toml"], "f")
        self.assertEqual(findings[0].command, "fasttool")

    def test_service_detected(self) -> None:
        findings = github.detect_entries(
            {"docker-compose.yml": "services:\n  db:\n    image: postgres\n"}, ["docker-compose.yml"], "s")
        self.assertEqual(findings[0].kind, "service")

    def test_python_library_without_scripts(self) -> None:
        findings = github.detect_entries({"pyproject.toml": '[project]\nname="lib"\n'}, ["pyproject.toml"], "lib")
        self.assertEqual(findings[0].kind, "library")

    def test_nothing_found(self) -> None:
        findings = github.detect_entries({}, ["src"], "unknown")
        self.assertEqual(findings[0].kind, "library")
        self.assertIn("已读取", findings[0].evidence)

    def test_monorepo_relative_path(self) -> None:
        # 键名带子目录前缀也要能识别（之前只看固定文件名，导致 monorepo 漏检）
        findings = github.detect_entries(
            {"packages/core/pyproject.toml": '[project.scripts]\ncore="core:main"\n'},
            ["packages"], "mono")
        self.assertEqual(findings[0].command, "core")
        self.assertIn("packages/core", findings[0].evidence)


class NamingTests(unittest.TestCase):
    def test_normalize(self) -> None:
        self.assertEqual(scaffold.normalize_id("Microsoft", "markitdown"), "microsoft.markitdown")

    def test_normalize_digits(self) -> None:
        self.assertEqual(scaffold.normalize_id("MG1937", "ASC"), "mg1937.asc")

    def test_normalize_underscore(self) -> None:
        self.assertEqual(scaffold.normalize_id("my_org", "my_tool"), "my-org.my-tool")

    def test_capability_name(self) -> None:
        self.assertEqual(scaffold.capability_name("markitdown"), "markitdown.run")

    def test_capability_name_digit_start(self) -> None:
        self.assertTrue(scaffold.capability_name("123tool").startswith("t"))


class LicenseTests(unittest.TestCase):
    def test_permissive(self) -> None:
        self.assertEqual(scaffold.license_verdict("MIT")[0], "ok")
        self.assertEqual(scaffold.license_verdict("Apache-2.0")[0], "ok")

    def test_copyleft(self) -> None:
        self.assertEqual(scaffold.license_verdict("GPL-3.0")[0], "caution")
        self.assertEqual(scaffold.license_verdict("AGPL-3.0")[0], "caution")

    def test_missing(self) -> None:
        verdict, text = scaffold.license_verdict("NOASSERTION")
        self.assertEqual(verdict, "block")
        self.assertIn("保留所有权利", text)


class BuildTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "draft"

    def test_generates_valid_plugin(self) -> None:
        draft = scaffold.build(make_audit(), self.out, intent="把 PDF 转成 Markdown")
        self.assertEqual(draft.plugin_id, "acme.tool")
        self.assertEqual(draft.capability, "tool.run")
        plugin = load(self.out)  # 生成物必须能通过 PSP 校验
        self.assertEqual(plugin.id, "acme.tool")
        self.assertEqual([c["name"] for c in plugin.capabilities], ["tool.run"])
        self.assertTrue((self.out / "AUDIT.md").is_file())
        self.assertTrue((self.out / "draft.json").is_file())

    def test_manifest_uses_detected_command(self) -> None:
        scaffold.build(make_audit(), self.out)
        manifest = json.loads((self.out / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["dependencies"][0]["executable"], "tool-cli")
        self.assertEqual(manifest["provenance"][0]["license"], "MIT")

    def test_adapter_is_not_a_fake_implementation(self) -> None:
        scaffold.build(make_audit(), self.out)
        code = (self.out / "capabilities.py").read_text(encoding="utf-8")
        self.assertIn("PSP-E015", code)
        self.assertIn("tool-cli", code)
        # 不允许出现"看起来能跑"的返回
        self.assertNotIn('"data":', code)

    def test_refuses_non_empty_dir(self) -> None:
        self.out.mkdir(parents=True)
        (self.out / "keep.txt").write_text("x", encoding="utf-8")
        with self.assertRaises(PspError) as ctx:
            scaffold.build(make_audit(), self.out)
        self.assertEqual(ctx.exception.code, "PSP-E009")
        self.assertTrue((self.out / "keep.txt").exists(), "拒绝时不能动已有文件")

    def test_service_project_warns(self) -> None:
        audit = make_audit()
        audit.findings = [github.Finding("service", "服务端项目", "docker-compose.yml")]
        draft = scaffold.build(audit, self.out)
        self.assertTrue(any("服务端" in w for w in draft.warnings))

    def test_no_license_blocks(self) -> None:
        audit = make_audit()
        audit.meta["license"] = None
        draft = scaffold.build(audit, self.out)
        self.assertEqual(draft.license_verdict, "block")
        self.assertTrue(any("许可证" in w for w in draft.warnings))

    def test_archived_warns(self) -> None:
        audit = make_audit()
        audit.meta["archived"] = True
        draft = scaffold.build(audit, self.out)
        self.assertTrue(any("归档" in w for w in draft.warnings))

    def test_audit_doc_contains_evidence(self) -> None:
        scaffold.build(make_audit(), self.out)
        doc = (self.out / "AUDIT.md").read_text(encoding="utf-8")
        self.assertIn("pyproject.toml: [project.scripts] tool-cli", doc)
        self.assertIn("待补清单", doc)
        self.assertIn("为什么不能一键生成完整插件", doc)

    def test_suggestions_come_from_readme(self) -> None:
        audit = make_audit()
        audit.readme = "# t\n\n## PDF\n\n## Installation\n\n- 提取图片\n"
        ideas = scaffold.suggest_capabilities(audit, "")
        self.assertIn("PDF", ideas)
        self.assertNotIn("Installation", ideas)
        self.assertIn("提取图片", ideas)


if __name__ == "__main__":
    unittest.main()
