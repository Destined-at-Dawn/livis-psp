# -*- coding: utf-8 -*-
"""允许 python -m psp 直接调用命令行。"""
import sys

from .cli import main

sys.exit(main())
