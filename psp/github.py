# -*- coding: utf-8 -*-
"""GitHub 仓库探测：只读元数据与少量清单文件，不做克隆、不执行任何脚本。

设计约束：
- 只走公开 API，不下载仓库压缩包（避免把不可信代码落到本地）。
- 每个文件单独取，总量与次数有上限，避免触发限流。
- 取不到就返回空，不编造。所有"推断"都必须带 evidence（来自哪个文件哪一行）。
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from .errors import PspError

API = "https://api.github.com"
UA = "psp-scaffold/0.1"
TIMEOUT = 20
MAX_FILE_BYTES = 400_000
MAX_FILES = 8

# 值得取内容来判断入口的清单文件，按优先级
MANIFEST_CANDIDATES = [
    "pyproject.toml", "setup.py", "setup.cfg", "package.json",
    "Cargo.toml", "go.mod", "Dockerfile", "docker-compose.yml",
    "server.json", "mcp.json", ".mcp.json",
]
DOC_CANDIDATES = ["README.md", "README.rst", "README.txt", "README"]
# 真正能定义"怎么调用"的清单文件；Dockerfile / mcp.json 不算入口清单
ENTRY_MANIFESTS = ["pyproject.toml", "setup.py", "setup.cfg", "package.json", "Cargo.toml", "go.mod"]

# monorepo 常见子目录：顶层找不到入口时进去看一眼
SUBDIR_HINTS = ["packages", "src", "app", "cli", "backend", "server", "python", "lib", "cmd"]
MAX_SUBDIRS = 3
MAX_SUBDIR_FILES = 4

URL_RE = re.compile(
    r"^(?:https?://)?(?:www\.)?github\.com[/:](?P<owner>[\w.-]+)/(?P<repo>[\w.-]+?)(?:\.git)?"
    r"(?:/(?:tree|blob)/(?P<ref>[^/]+))?/?(?:[?#].*)?$",
    re.I,
)


def _token() -> str:
    for name in ("GITHUB_TOKEN", "GH_TOKEN"):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    # 退回 gh CLI 的凭据，取不到就算了（公开仓库匿名也能读，只是限流低）
    try:
        result = subprocess.run(["gh", "auth", "token"], capture_output=True, timeout=8,
                                shell=False, text=True)
        if result.returncode == 0:
            return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def parse_repo_url(text: str) -> tuple[str, str, str]:
    """返回 (owner, repo, ref)。ref 可能为空。"""
    match = URL_RE.match((text or "").strip())
    if not match:
        raise PspError("PSP-E009", f"看不懂这个仓库地址：{text!r}",
                       detail={"hint": "形如 https://github.com/owner/repo"})
    return match.group("owner"), match.group("repo"), (match.group("ref") or "")


class GitHub:
    def __init__(self, token: str | None = None):
        self.token = token if token is not None else _token()
        self.calls = 0

    def _get(self, path: str) -> dict | list | None:
        url = f"{API}{path}"
        request = urllib.request.Request(url, headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": UA,
            "X-GitHub-Api-Version": "2022-11-28",
            **({"Authorization": f"Bearer {self.token}"} if self.token else {}),
        })
        self.calls += 1
        try:
            # 公开 API 必须直连，不能走本地代理（代理只放行浏览器时会被拦）
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(request, timeout=TIMEOUT) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            if exc.code in (403, 429):
                raise PspError("PSP-E011", "GitHub 接口限流，请稍后重试或设置 GITHUB_TOKEN",
                               detail={"status": exc.code}) from exc
            raise PspError("PSP-E010", f"GitHub 返回 {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise PspError("PSP-E010", f"连不上 GitHub：{exc}") from exc

    def repo(self, owner: str, repo: str) -> dict:
        data = self._get(f"/repos/{owner}/{repo}")
        if not isinstance(data, dict):
            raise PspError("PSP-E010", f"仓库不存在或不可访问：{owner}/{repo}")
        return data

    def tree(self, owner: str, repo: str, ref: str = "") -> list[str]:
        """顶层条目名。ref 为空时用默认分支。"""
        return self.dir_list(owner, repo, "", ref)

    def dir_list(self, owner: str, repo: str, path: str = "", ref: str = "") -> list[str]:
        api = f"/repos/{owner}/{repo}/contents"
        if path:
            api += "/" + urllib.parse.quote(path.strip("/"))
        if ref:
            api += f"?ref={urllib.parse.quote(ref)}"
        data = self._get(api)
        if not isinstance(data, list):
            return []
        return [str(item.get("name") or "") for item in data]

    def file(self, owner: str, repo: str, path: str, ref: str = "") -> str:
        """取单文件文本。超过上限或非文本返回空串。"""
        api = f"/repos/{owner}/{repo}/contents/{urllib.parse.quote(path)}"
        if ref:
            api += f"?ref={urllib.parse.quote(ref)}"
        data = self._get(api)
        if not isinstance(data, dict):
            return ""
        if int(data.get("size") or 0) > MAX_FILE_BYTES:
            return ""
        if data.get("encoding") != "base64":
            return ""
        try:
            raw = base64.b64decode(data.get("content") or "")
            return raw.decode("utf-8", "replace")
        except (ValueError, TypeError):
            return ""


@dataclass
class Finding:
    """一条探测结论，必须带证据来源。"""
    kind: str            # cli | library | service | mcp | unknown
    detail: str
    evidence: str        # 例如 "pyproject.toml: [project.scripts]"
    command: str = ""    # cli 类型时的真实命令名，用于生成 adapter

    def as_dict(self) -> dict:
        out = {"kind": self.kind, "detail": self.detail, "evidence": self.evidence}
        if self.command:
            out["command"] = self.command
        return out


@dataclass
class Audit:
    owner: str
    repo: str
    meta: dict = field(default_factory=dict)
    files: list[str] = field(default_factory=list)
    manifests: dict[str, str] = field(default_factory=dict)
    readme: str = ""
    findings: list[Finding] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.repo}"

    @property
    def license_id(self) -> str:
        lic = (self.meta.get("license") or {})
        return str(lic.get("spdx_id") or "NOASSERTION")

    @property
    def commit_hint(self) -> str:
        return str(self.meta.get("default_branch") or "main")

    def as_dict(self) -> dict:
        return {
            "repo": self.full_name,
            "url": self.meta.get("html_url"),
            "license": self.license_id,
            "stars": self.meta.get("stargazers_count"),
            "language": self.meta.get("language"),
            "archived": bool(self.meta.get("archived")),
            "pushed_at": self.meta.get("pushed_at"),
            "default_branch": self.commit_hint,
            "manifests_read": sorted(self.manifests),
            "findings": [f.as_dict() for f in self.findings],
            "notes": self.notes,
        }


def audit(owner: str, repo: str, *, ref: str = "", client: GitHub | None = None) -> Audit:
    """采集仓库事实。这是唯一与网络交互的地方，其余环节都是纯函数，便于测试。"""
    client = client or GitHub()
    meta = client.repo(owner, repo)
    report = Audit(owner=owner, repo=repo, meta=meta)
    report.files = client.tree(owner, repo, ref)

    wanted = [name for name in MANIFEST_CANDIDATES if name in report.files]
    wanted += [name for name in DOC_CANDIDATES if name in report.files][:1]
    for name in wanted[:MAX_FILES]:
        content = client.file(owner, repo, name, ref)
        if not content:
            continue
        if name.lower().startswith("readme"):
            report.readme = content
        else:
            report.manifests[name] = content

    # 顶层没有"能定义入口"的清单时，进常见子目录看一眼；
    # 注意不能用 MANIFEST_CANDIDATES 判断，Dockerfile 会让条件永远为假
    if not any(name in report.files for name in ENTRY_MANIFESTS):
        for sub in [d for d in report.files if d in SUBDIR_HINTS][:MAX_SUBDIRS]:
            names = client.dir_list(owner, repo, sub, ref)
            direct = [n for n in MANIFEST_CANDIDATES if n in names][:MAX_SUBDIR_FILES]
            for name in direct:
                content = client.file(owner, repo, f"{sub}/{name}", ref)
                if content:
                    report.manifests[f"{sub}/{name}"] = content
            for child in [] if direct else names[:MAX_SUBDIR_FILES]:
                child_names = client.dir_list(owner, repo, f"{sub}/{child}", ref)
                hit = [n for n in MANIFEST_CANDIDATES if n in child_names][:1]
                for name in hit:
                    content = client.file(owner, repo, f"{sub}/{child}/{name}", ref)
                    if content:
                        report.manifests[f"{sub}/{child}/{name}"] = content

    report.findings = detect_entries(report.manifests, report.files, repo)
    if not report.findings:
        report.findings = [Finding("unknown", "未在清单文件里找到可执行入口", "已读取：" +
                                   (", ".join(sorted(report.manifests)) or "无"))]
    if meta.get("archived"):
        report.notes.append("仓库已归档（archived），上游不再维护，接进来要自己养")
    if not meta.get("license"):
        report.notes.append("仓库没有许可证：按【保留所有权利】处理，不得复制代码")
    return report


# ---------- 入口探测（纯函数，可单测） ----------

def _find(manifests: dict[str, str], filename: str) -> tuple[str, str]:
    """按文件名后缀匹配，兼容 monorepo 的子目录路径。"""
    for name, text in manifests.items():
        if name.lower().endswith(filename.lower()):
            return text, name
    return "", ""


def detect_entries(manifests: dict[str, str], files: list[str], repo: str) -> list[Finding]:
    out: list[Finding] = []

    py, py_name = _find(manifests, "pyproject.toml")
    if py:
        for name, target in _pyproject_scripts(py):
            out.append(Finding("cli", f"pip 安装后可用命令 `{name}`（→ {target}）",
                               f"{py_name}: [project.scripts] {name}", command=name))

    setup, setup_name = _find(manifests, "setup.py")
    if not setup:
        setup, setup_name = _find(manifests, "setup.cfg")
    if setup:
        for name in _setup_scripts(setup):
            out.append(Finding("cli", f"pip 安装后可用命令 `{name}`", f"{setup_name}: console_scripts",
                               command=name))

    pkg, pkg_name = _find(manifests, "package.json")
    if pkg:
        try:
            data = json.loads(pkg)
        except ValueError:
            data = {}
        bins = data.get("bin")
        if isinstance(bins, str):
            out.append(Finding("cli", f"npm 安装后可用命令 `{repo}`（→ {bins}）", f"{pkg_name}: bin",
                               command=repo))
        elif isinstance(bins, dict):
            for name, target in bins.items():
                out.append(Finding("cli", f"npm 安装后可用命令 `{name}`（→ {target}）",
                                   f"{pkg_name}: bin.{name}", command=name))

    cargo, cargo_name = _find(manifests, "Cargo.toml")
    if cargo:
        for name in re.findall(r"\[\[bin\]\][^\[]*?name\s*=\s*\"([^\"]+)\"", cargo, re.S):
            out.append(Finding("cli", f"cargo 构建后产出二进制 `{name}`", f"{cargo_name}: [[bin]]",
                               command=name))

    if "go.mod" in files and not out:
        out.append(Finding("cli", "Go 项目，需先编译出二进制再调用（本机未验证编译）", "go.mod 存在"))

    compose, compose_name = _find(manifests, "docker-compose.yml")
    if compose and ("services:" in compose.lower() or "image:" in compose.lower()):
        out.append(Finding("service", "这是服务端项目，需要数据库/容器；不适合做成插件，建议走 api 模式",
                           f"{compose_name} 含 services/image"))

    if any(name in files for name in ("server.json", "mcp.json", ".mcp.json")) or "mcp" in [f.lower() for f in files]:
        out.append(Finding("mcp", "疑似 MCP 服务端；PSP v1 未实现 mcp runtime，需另行适配", "存在 MCP 相关文件"))

    if not out and py:
        out.append(Finding("library", "是 Python 库，没有命令行入口；只能通过代码调用（api 模式需自建包装）",
                           f"{py_name} 无 scripts 段"))
    if not out:
        out.append(Finding("library", "未探测到可执行入口，可能是库或需要构建后使用",
                           "已读取：" + (", ".join(sorted(manifests)) or "无") + "；顶层条目：" +
                           ", ".join(sorted(files)[:8])))
    return out


def _pyproject_scripts(text: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for section in ("project.scripts", "tool.poetry.scripts"):
        pattern = rf"\[{re.escape(section)}\](.*?)(?=\n\[|\Z)"
        match = re.search(pattern, text, re.S)
        if not match:
            continue
        for line in match.group(1).splitlines():
            row = re.match(r"\s*([\w.:-]+)\s*=\s*[\"']([^\"']+)[\"']", line)
            if row:
                out.append((row.group(1), row.group(2)))
    return out


def _setup_scripts(text: str) -> list[str]:
    names = []
    for block in re.findall(r"console_scripts[\"']?\s*[:=]\s*\[(.*?)\]", text, re.S):
        for line in block.splitlines():
            row = re.match(r"\s*[\"']([\w.:-]+)\s*=", line)
            if row:
                names.append(row.group(1))
    return names
