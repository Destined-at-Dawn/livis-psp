# -*- coding: utf-8 -*-
"""开源前脱敏扫描。

通用模式不依赖具体项目，可以直接放进公开仓库；项目相关的敏感词用
`--words 词表文件` 传入，词表本身不提交。

用法：
    python tools/scrub_check.py .
    python tools/scrub_check.py . --words ../.scrub-words.txt

退出码：0 = 干净，1 = 命中。
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

TEXT_SUFFIX = {".py", ".md", ".json", ".txt", ".html", ".css", ".js", ".yml", ".yaml", ".toml", ".cfg", ".ini"}
SKIP_DIRS = {".git", "__pycache__", ".psp", "node_modules", ".venv", "dist", "build"}

PATTERNS: list[tuple[str, re.Pattern]] = [
    # 盘符限定 A-F：既能抓真实路径（C:\Users、F:\data），又不会被
    # 源码里的转义序列误伤（如 "services:\n" 里的 s:\n、"b:\n"）
    ("Windows 绝对路径", re.compile(r"(?i)\b[a-f]:\\(?![nrtbfv])")),
    ("Windows 用户目录", re.compile(r"(?i)[A-F]:\\Users\\[^\\/\s\"']+")),
    ("POSIX 家目录", re.compile(r"/(?:home|Users)/[A-Za-z0-9._-]+/")),
    ("邮箱地址", re.compile(r"[\w.+-]+@[\w-]+\.(?:com|cn|org|net|edu|io|dev)")),
    # sk-test / ghp_test 这类明显是测试占位，不算泄露
    ("GitHub/OpenAI 风格密钥",
     re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|sk-(?!test)[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b")),
    ("私网地址", re.compile(r"\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b")),
    ("疑似激活码", re.compile(r"\b[A-Z]{4,8}-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}\b")),
]


def load_words(path: Path | None) -> list[str]:
    if path is None or not path.is_file():
        return []
    words = []
    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if text and not text.startswith("#"):
            words.append(text)
    return words


def iter_files(root: Path):
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix.lower() in TEXT_SUFFIX or path.name in {"LICENSE", ".gitignore"}:
            yield path


def scan_text(text: str, name: str, words: list[str]) -> list[str]:
    hits: list[str] = []
    for label, pattern in PATTERNS:
        for match in pattern.finditer(text):
            line_no = text.count("\n", 0, match.start()) + 1
            hits.append(f"{name}:{line_no}  {label}  -> {match.group(0)[:60]}")
    for word in words:
        start = 0
        while True:
            idx = text.find(word, start)
            if idx < 0:
                break
            line_no = text.count("\n", 0, idx) + 1
            hits.append(f"{name}:{line_no}  敏感词  -> {word}")
            start = idx + len(word)
    return hits


def main() -> int:
    parser = argparse.ArgumentParser(description="脱敏扫描")
    parser.add_argument("root", nargs="?", default=".")
    parser.add_argument("--words", help="敏感词表文件，每行一个词")
    parser.add_argument("--self", dest="check_self", action="store_true",
                        help="连本脚本一起扫描（默认跳过自身，避免自己的规则命中自己）")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    words = load_words(Path(args.words) if args.words else None)
    me = Path(__file__).resolve()

    hits: list[str] = []
    scanned = 0
    for path in iter_files(root):
        if not args.check_self and path.resolve() == me:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        scanned += 1
        rel = path.relative_to(root).as_posix()
        hits.extend(scan_text(text, rel, words))

    print(f"扫描 {scanned} 个文本文件，敏感词 {len(words)} 个")
    if hits:
        print(f"\n命中 {len(hits)} 处：")
        for line in hits[:200]:
            print("  " + line)
        if len(hits) > 200:
            print(f"  … 其余 {len(hits) - 200} 处省略")
        return 1
    print("未发现敏感信息。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
