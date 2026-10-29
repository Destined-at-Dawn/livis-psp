# -*- coding: utf-8 -*-
"""测试包：把仓库根加入 sys.path，使 `python -m unittest discover tests` 可直接跑。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
