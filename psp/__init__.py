# -*- coding: utf-8 -*-
"""PSP —— 插件接入标准协议的参考实现。

只依赖 Python 标准库。宿主可以是任何应用；本包不假定宿主的产品形态。
"""
from .errors import CODES, PspError  # noqa: F401
from .executor import Executor  # noqa: F401
from .manifest import Plugin, load, validate  # noqa: F401
from .protocol import Canceller, Request, parse_request  # noqa: F401
from .registry import Registry  # noqa: F401

API_VERSION = "psp/v1"
__version__ = "0.1.0"
