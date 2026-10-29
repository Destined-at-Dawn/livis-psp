# -*- coding: utf-8 -*-
"""协议层测试：请求解析、响应结构、截断、取消。"""
from __future__ import annotations

import json
import unittest

from psp.errors import PspError
from psp.protocol import (Canceller, Request, fail, ok, parse_request, truncate)


class RequestTests(unittest.TestCase):
    def test_minimal_request(self) -> None:
        request = parse_request({"capability": "apk.search", "params": {"query": "x"}})
        self.assertEqual(request.capability, "apk.search")
        self.assertTrue(request.request_id)
        self.assertEqual(request.timeout_ms, 30_000)

    def test_missing_capability(self) -> None:
        with self.assertRaises(PspError) as ctx:
            parse_request({"params": {}})
        self.assertEqual(ctx.exception.code, "PSP-E009")

    def test_params_must_be_object(self) -> None:
        with self.assertRaises(PspError):
            parse_request({"capability": "a.b", "params": [1, 2]})

    def test_timeout_bounds(self) -> None:
        with self.assertRaises(PspError):
            parse_request({"capability": "a.b", "timeout_ms": 0})
        with self.assertRaises(PspError):
            parse_request({"capability": "a.b", "timeout_ms": 10 ** 9})

    def test_pagination_defaults(self) -> None:
        request = parse_request({"capability": "a.b", "params": {}})
        self.assertEqual(request.page(), (1, 50))

    def test_pagination_clamped(self) -> None:
        request = parse_request({"capability": "a.b", "params": {"page": 3, "page_size": 9999}})
        self.assertEqual(request.page(), (3, 500))


class ResponseTests(unittest.TestCase):
    def test_ok_shape(self) -> None:
        request = Request(capability="a.b")
        payload = ok(request, {"x": 1}, warnings=["w"])
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["request_id"], request.request_id)
        self.assertIsNone(payload["error"])
        self.assertEqual(payload["warnings"], ["w"])

    def test_error_status_mapping(self) -> None:
        request = Request(capability="a.b")
        self.assertEqual(fail(request, PspError("PSP-E007", "超时"))["status"], "timeout")
        self.assertEqual(fail(request, PspError("PSP-E008", "取消"))["status"], "cancelled")
        self.assertEqual(fail(request, PspError("PSP-E006", "缺引擎"))["status"], "unsupported")
        self.assertEqual(fail(request, PspError("PSP-E009", "参数错"))["status"], "error")

    def test_error_code_is_machine_readable(self) -> None:
        request = Request(capability="a.b")
        payload = fail(request, PspError("PSP-E010", "坏文件", detail={"k": "v"}))
        self.assertEqual(payload["error"]["code"], "PSP-E010")
        self.assertEqual(payload["error"]["detail"], {"k": "v"})


class TruncateTests(unittest.TestCase):
    def test_small_payload_untouched(self) -> None:
        data, warnings = truncate({"a": [1, 2, 3]}, budget=10_000)
        self.assertEqual(data, {"a": [1, 2, 3]})
        self.assertEqual(warnings, [])

    def test_large_list_cut(self) -> None:
        rows = [{"i": i, "text": "x" * 50} for i in range(2000)]
        data, warnings = truncate({"results": rows}, budget=20_000)
        self.assertLess(len(data["results"]), 2000)
        self.assertTrue(warnings)

    def test_extreme_payload_falls_back_to_summary(self) -> None:
        data, warnings = truncate({"blob": "y" * 500_000}, budget=5_000)
        self.assertTrue(data.get("truncated"))
        self.assertTrue(warnings)


class CancellerTests(unittest.TestCase):
    def test_cancel_flow(self) -> None:
        canceller = Canceller()
        canceller.register("r1")
        self.assertFalse(canceller.is_cancelled("r1"))
        self.assertTrue(canceller.cancel("r1"))
        self.assertTrue(canceller.is_cancelled("r1"))
        canceller.release("r1")
        self.assertFalse(canceller.is_cancelled("r1"))

    def test_cancel_unknown(self) -> None:
        self.assertFalse(Canceller().cancel("nope"))


if __name__ == "__main__":
    unittest.main()
