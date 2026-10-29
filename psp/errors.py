# -*- coding: utf-8 -*-
"""PSP 错误码。

协议里 error.code 必须是本表内的稳定字符串：调用方可以据此分支处理，
不必解析 message 文案。新增错误码只追加，不复用旧码。
"""
from __future__ import annotations


class PspError(RuntimeError):
    """所有可预期失败都抛这个，带稳定 code 与可选 detail。"""

    def __init__(self, code: str, message: str, *, detail: object = None):
        super().__init__(message)
        if code not in CODES:
            raise ValueError(f"未登记的错误码：{code}")
        self.code = code
        self.message = message
        self.detail = detail

    def as_dict(self) -> dict:
        payload = {"code": self.code, "message": self.message}
        if self.detail is not None:
            payload["detail"] = self.detail
        return payload


CODES: dict[str, str] = {
    # manifest / 装载
    "PSP-E001": "manifest_invalid",
    "PSP-E002": "id_invalid",
    "PSP-E003": "api_version_unsupported",
    "PSP-E004": "capability_unknown",
    "PSP-E005": "permission_denied",
    "PSP-E006": "engine_missing",
    "PSP-E007": "timeout",
    "PSP-E008": "cancelled",
    "PSP-E009": "input_invalid",
    "PSP-E010": "artifact_invalid",
    "PSP-E011": "resource_limit",
    "PSP-E012": "registry_conflict",
    "PSP-E013": "version_incompatible",
    "PSP-E014": "dependency_missing",
    "PSP-E015": "unsupported_capability",
    "PSP-E999": "internal_error",
}

# 这些状态表示"能力存在但当前环境无法执行"，调用方可以改为提示用户安装依赖，
# 与真正的输入错误区分开。
ENVIRONMENTAL = {"PSP-E006", "PSP-E014", "PSP-E015"}


def is_environmental(code: str) -> bool:
    return code in ENVIRONMENTAL
