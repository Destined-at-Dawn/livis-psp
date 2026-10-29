# -*- coding: utf-8 -*-
"""端到端：装插件 → 走路由器执行能力 → 校验结果与错误码。

覆盖验收清单中当前环境可执行的部分；无法执行的项（jadx/apktool 缺失）
在这里断言的是"返回 unsupported 且给出原因"，不是"通过"。
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

from psp.errors import PspError
from psp.executor import Executor
from psp.protocol import Canceller, Request
from psp.registry import Registry
from psp.runtime import run_external

from tests import fixtures

PLUGIN_SRC = Path(__file__).resolve().parent.parent / "plugins" / "apk-inspector"


class PluginE2ETests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.registry = Registry(cls.root / "home")
        cls.registry.install(PLUGIN_SRC)
        cls.executor = Executor(cls.registry)
        cls.apk = fixtures.sample_apk(cls.root / "sample.apk")
        cls.multi = fixtures.sample_apk(cls.root / "multi.apk", multi_dex=True)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def run_cap(self, capability: str, **params) -> dict:
        return self.executor.execute({"capability": capability, "params": params})

    # ---------- 验收 1-4 ----------

    def test_inspect(self) -> None:
        response = self.run_cap("apk.inspect", apk_path=str(self.apk))
        self.assertEqual(response["status"], "ok", response)
        data = response["data"]
        self.assertEqual(data["package"], "com.example.demo")
        self.assertEqual(data["versionName"], "2.3.1")
        self.assertIn("android.permission.INTERNET", data["permissions"])
        self.assertIn("com.example.demo.LoginActivity", data["components"]["activity"])

    def test_search_class_name(self) -> None:
        response = self.run_cap("apk.search", apk_path=str(self.apk), query="LoginActivity", kind="class")
        self.assertEqual(response["status"], "ok")
        values = [r["value"] for r in response["data"]["results"]["class"]]
        self.assertTrue(any("LoginActivity" in v for v in values), values)

    def test_search_method_name(self) -> None:
        response = self.run_cap("apk.search", apk_path=str(self.apk), query="doLogin", kind="method")
        names = [r["method"] for r in response["data"]["results"]["method"]]
        self.assertIn("doLogin", names)

    def test_search_chinese_string(self) -> None:
        response = self.run_cap("apk.search", apk_path=str(self.apk), query="登录失败", kind="string")
        values = [r["value"] for r in response["data"]["results"]["string"]]
        self.assertTrue(any("登录失败" in v for v in values), values[:5])

    def test_search_english_string(self) -> None:
        response = self.run_cap("apk.search", apk_path=str(self.apk), query="api/v2/login", kind="string")
        self.assertGreaterEqual(response["data"]["total"], 1)

    def test_search_field(self) -> None:
        response = self.run_cap("apk.search", apk_path=str(self.apk), query="sessionKey", kind="field")
        fields = [r["field"] for r in response["data"]["results"]["field"]]
        self.assertIn("sessionKey", fields)

    def test_multi_dex_search(self) -> None:
        response = self.run_cap("apk.search", apk_path=str(self.multi), query="pay", kind="any")
        data = response["data"]
        self.assertGreaterEqual(data["total"], 1)
        dexes = {row.get("dex") for rows in data["results"].values() for row in rows}
        self.assertIn("classes2.dex", dexes, "多 DEX 时搜索结果应覆盖所有 DEX")

    def test_case_insensitive_default(self) -> None:
        upper = self.run_cap("apk.search", apk_path=str(self.apk), query="DOLOGIN", kind="method")
        self.assertGreaterEqual(upper["data"]["total"], 1)

    def test_regex_search(self) -> None:
        response = self.run_cap("apk.search", apk_path=str(self.apk), query=r"^do[A-Z]\w+$",
                                kind="method", regex=True)
        self.assertGreaterEqual(response["data"]["total"], 1)

    # ---------- 组合与引用 ----------

    def test_combined_and(self) -> None:
        # AND 在类层面求交：LoginActivity 这个类同时有 doLogin 方法与 sessionKey 字段
        response = self.run_cap("apk.search.combined", apk_path=str(self.apk), mode="and",
                                terms=[{"kind": "method", "value": "doLogin"},
                                       {"kind": "field", "value": "sessionKey"}])
        self.assertEqual(response["status"], "ok", response)
        self.assertGreaterEqual(response["data"]["total"], 1)
        self.assertIn("com.example.demo.LoginActivity", response["data"]["classes"])

    def test_combined_or(self) -> None:
        response = self.run_cap("apk.search.combined", apk_path=str(self.apk), mode="or",
                                terms=[{"kind": "class", "value": "LoginActivity"},
                                       {"kind": "class", "value": "ApiClient"}])
        self.assertEqual(response["status"], "ok")
        self.assertGreaterEqual(response["data"]["total"], 2)

    def test_combined_string_term_warns(self) -> None:
        response = self.run_cap("apk.search.combined", apk_path=str(self.apk), mode="and",
                                terms=[{"kind": "string", "value": "登录失败"}])
        self.assertEqual(response["status"], "ok")
        self.assertTrue(any("存在性" in w for w in response["warnings"]))

    def test_references_class(self) -> None:
        response = self.run_cap("apk.references", apk_path=str(self.apk),
                                target={"kind": "class", "value": "com.example.demo.LoginActivity"})
        data = response["data"]
        self.assertTrue(data["supported"])
        self.assertGreaterEqual(data["counts"]["classes"], 1)
        methods = {m["method"] for m in data["methods"]}
        self.assertIn("doLogin", methods)

    def test_references_string_is_limited(self) -> None:
        response = self.run_cap("apk.references", apk_path=str(self.apk),
                                target={"kind": "string", "value": "api/v2/login"})
        data = response["data"]
        self.assertFalse(data["supported"], "字符串反查在 P0 不应声称支持")
        self.assertTrue(response["warnings"])

    def test_references_unknown_kind(self) -> None:
        response = self.run_cap("apk.references", apk_path=str(self.apk),
                                target={"kind": "method", "value": "x"})
        self.assertEqual(response["status"], "unsupported")

    # ---------- 日志 ----------

    def test_log_triage(self) -> None:
        log = (
            "10-27 10:00:01.123 E/AndroidRuntime: FATAL EXCEPTION: main\n"
            "    Process: com.example.demo, PID: 1234\n"
            "    java.lang.NullPointerException: Attempt to invoke virtual method\n"
            "        at com.example.demo.LoginActivity.doLogin(LoginActivity.java:88)\n"
            "        at android.app.Activity.performCreate(Activity.java:8000)\n"
        )
        response = self.run_cap("apk.log.triage", text=log)
        data = response["data"]
        self.assertIn("com.example.demo", data["packages"])
        self.assertTrue(any("NullPointerException" in e for e in data["exceptions"]))
        frames = {(f["class"], f["method"]) for f in data["frames"]}
        self.assertIn(("com.example.demo.LoginActivity", "doLogin"), frames)
        self.assertTrue(data["suggested_searches"])

    def test_log_triage_requires_input(self) -> None:
        response = self.run_cap("apk.log.triage")
        self.assertEqual(response["status"], "error")
        self.assertEqual(response["error"]["code"], "PSP-E009")

    # ---------- 报告 ----------

    def test_report(self) -> None:
        response = self.run_cap("apk.report", apk_path=str(self.apk),
                                searches=[{"kind": "class", "value": "LoginActivity"}],
                                log_text="Process: com.example.demo, PID: 1\n"
                                          "at com.example.demo.LoginActivity.doLogin(LoginActivity.java:88)")
        self.assertEqual(response["status"], "ok")
        markdown = response["data"]["markdown"]
        self.assertIn("# APK 分析报告", markdown)
        self.assertIn("能力边界", markdown)
        self.assertIn("证据", markdown)

    # ---------- 验收 7-8：引擎缺失必须如实标记 ----------

    def test_decompile_unsupported_when_engine_missing(self) -> None:
        response = self.run_cap("apk.class.decompile", apk_path=str(self.apk),
                                class_name="com.example.demo.LoginActivity")
        self.assertEqual(response["status"], "unsupported", "未安装 jadx 时必须返回 unsupported")
        self.assertEqual(response["error"]["code"], "PSP-E006")
        self.assertIn("jadx", response["error"]["detail"]["engine"])

    def test_smali_unsupported_when_engine_missing(self) -> None:
        response = self.run_cap("apk.smali.inspect", apk_path=str(self.apk),
                                class_name="com.example.demo.LoginActivity")
        self.assertEqual(response["status"], "unsupported")
        self.assertEqual(response["error"]["code"], "PSP-E006")

    # ---------- 验收 9-11：错误输入 ----------

    def test_no_result(self) -> None:
        response = self.run_cap("apk.search", apk_path=str(self.apk), query="zzz_not_exist_zzz")
        self.assertEqual(response["status"], "ok")
        self.assertEqual(response["data"]["total"], 0)
        self.assertEqual(response["data"]["results"]["string"], [])

    def test_empty_query_rejected(self) -> None:
        response = self.run_cap("apk.search", apk_path=str(self.apk), query="  ")
        self.assertEqual(response["status"], "error")
        self.assertEqual(response["error"]["code"], "PSP-E009")

    def test_missing_apk_path(self) -> None:
        response = self.run_cap("apk.inspect")
        self.assertEqual(response["status"], "error")
        self.assertEqual(response["error"]["code"], "PSP-E009")

    def test_nonexistent_apk(self) -> None:
        response = self.run_cap("apk.inspect", apk_path=str(self.root / "nope.apk"))
        self.assertEqual(response["status"], "error")
        self.assertEqual(response["error"]["code"], "PSP-E010")

    def test_corrupt_apk(self) -> None:
        bad = self.root / "corrupt.apk"
        bad.write_bytes(b"PK\x03\x04" + b"\x00" * 100)
        response = self.run_cap("apk.inspect", apk_path=str(bad))
        self.assertEqual(response["status"], "error")
        self.assertIn(response["error"]["code"], {"PSP-E010", "PSP-E011"})

    def test_chinese_path_with_spaces(self) -> None:
        folder = self.root / "中文 目录"
        folder.mkdir(exist_ok=True)
        target = fixtures.sample_apk(folder / "测试 应用.apk")
        response = self.run_cap("apk.inspect", apk_path=str(target))
        self.assertEqual(response["status"], "ok", response)
        self.assertEqual(response["data"]["package"], "com.example.demo")

    # ---------- 验收 12：超时与取消 ----------

    def test_external_timeout(self) -> None:
        with self.assertRaises(PspError) as ctx:
            run_external([sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.4)
        self.assertEqual(ctx.exception.code, "PSP-E007")

    def test_cancel_before_execution(self) -> None:
        canceller = Canceller()
        executor = Executor(self.registry, canceller=canceller)
        request = Request(capability="apk.search", params={"apk_path": str(self.apk), "query": "x"},
                          request_id="cancel-me")
        canceller.register("cancel-me")
        canceller.cancel("cancel-me")
        response = executor.execute_request(request)
        self.assertEqual(response["status"], "cancelled")
        self.assertEqual(response["error"]["code"], "PSP-E008")

    # ---------- 验收 13-14：权限最小化与启停卸载 ----------

    def test_no_network_declared(self) -> None:
        plugin = self.registry.plugin("org.livis.apk-inspector")
        self.assertFalse(plugin.permissions.get("network"), "APK 分析不应声明联网")
        self.assertEqual(plugin.permissions.get("device"), [])

    def test_disable_then_exec_fails(self) -> None:
        home = self.root / "home-disable"
        registry = Registry(home)
        registry.install(PLUGIN_SRC)
        executor = Executor(registry)
        registry.set_enabled("org.livis.apk-inspector", False)
        response = executor.execute({"capability": "apk.inspect", "params": {"apk_path": str(self.apk)}})
        self.assertEqual(response["status"], "error")
        self.assertEqual(response["error"]["code"], "PSP-E004")
        registry.set_enabled("org.livis.apk-inspector", True)
        retry = executor.execute({"capability": "apk.inspect", "params": {"apk_path": str(self.apk)}})
        self.assertEqual(retry["status"], "ok")

    def test_uninstall_does_not_break_registry(self) -> None:
        home = self.root / "home-uninstall"
        registry = Registry(home)
        registry.install(PLUGIN_SRC)
        registry.uninstall("org.livis.apk-inspector")
        self.assertEqual(registry.rows(), [])
        self.assertEqual(registry.capabilities(), [])
        # 注册表仍可继续使用（相当于宿主核心功能不受影响）
        registry.install(PLUGIN_SRC)
        self.assertEqual(len(registry.rows()), 1)

    def test_evidence_redacted(self) -> None:
        response = self.run_cap("apk.search", apk_path=str(self.apk), query="login", kind="class")
        evidence = response["evidence"]
        self.assertTrue(evidence["artifacts"][0]["sha256"])
        dumped = str(evidence)
        self.assertNotIn(str(self.root), dumped, "证据里不应出现测试机的绝对路径")
        # 同时不应泄露当前用户目录名；用运行时取到值判断，避免把机器信息写进测试
        user = Path.home().name
        if user and len(user) > 2:
            self.assertNotIn(user, dumped, "证据里不应出现用户名")


class CliTests(unittest.TestCase):
    def test_validate_cli(self) -> None:
        from psp.cli import main

        self.assertEqual(main(["validate", str(PLUGIN_SRC)]), 0)

    def test_list_cli_on_empty_home(self) -> None:
        from psp.cli import main

        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(main(["--home", tmp, "list"]), 0)


if __name__ == "__main__":
    unittest.main()
