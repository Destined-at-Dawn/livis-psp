# -*- coding: utf-8 -*-
"""离线口播文本、字幕与会议纪要。声学转写只在调用方给出本地模型时发生。"""
from __future__ import annotations

import importlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from psp.errors import PspError

MAX_CUES = 2000
MAX_TEXT = 200_000
MAX_MEDIA_BYTES = 512 * 1024 * 1024
MEDIA_SUFFIXES = {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".mp4", ".mkv", ".webm", ".mov"}

ZH_PHRASES = ("怎么说呢", "就是说", "然后呢", "你知道吧", "那个那个")
EN_PHRASES = ("you know", "i mean")
TIME_RE = re.compile(
    r"(?P<sh>\d{2}):(?P<sm>\d{2}):(?P<ss>\d{2})[,.](?P<sms>\d{3})\s*-->\s*"
    r"(?P<eh>\d{2}):(?P<em>\d{2}):(?P<es>\d{2})[,.](?P<ems>\d{3})"
)
ACTION_RE = re.compile(r"(待办|TODO|To-Do|行动项|请.{1,40}负责|需要在)", re.IGNORECASE)
QUESTION_RE = re.compile(r"[?？]|是否|要不要|待确认")
DECISION_RE = re.compile(r"决定|结论|同意|确认采用|达成一致")

INSTALL_HINTS = {
    "whisper": "pip install -U openai-whisper，并自行准备本地模型文件。本插件不下载权重。还需要本机已有 ffmpeg。",
    "faster-whisper": "pip install faster-whisper。调用时必须把 model_path 指到本地模型目录，并只使用 local_files_only。",
    "sherpa-onnx": "可把 sherpa-onnx 放入 PATH 供探测。本版本没有验证过的离线参数契约，因此即使探测到也不调用。",
}


def probe() -> dict:
    return {
        "whisper": {"available": bool(shutil.which("whisper")), "kind": "binary"},
        "faster-whisper": {"available": importlib.util.find_spec("faster_whisper") is not None, "kind": "python"},
        "sherpa-onnx": {"available": bool(shutil.which("sherpa-onnx")), "kind": "binary"},
    }


def load_faster_whisper():
    return importlib.import_module("faster_whisper")


def run_process(argv: list[str], cwd: Path, timeout: float) -> dict:
    if not argv or not all(isinstance(item, str) for item in argv):
        raise PspError("PSP-E009", "argv 必须是字符串数组")
    env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "LANG") if os.environ.get(key)}
    env.setdefault("LANG", "C.UTF-8")
    try:
        completed = subprocess.run(
            argv,
            cwd=str(cwd),
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            shell=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise PspError("PSP-E007", "转写进程超时") from exc
    except OSError as exc:
        raise PspError("PSP-E006", f"无法启动转写进程：{exc}") from exc
    return {
        "code": completed.returncode,
        "stdout": completed.stdout.decode("utf-8", "replace")[:4000],
        "stderr": completed.stderr.decode("utf-8", "replace")[:4000],
    }


def whisper_argv(audio: Path, model: Path, out_dir: Path, language: str | None) -> list[str]:
    argv = [
        "whisper", str(audio),
        "--model", str(model),
        "--output_format", "json",
        "--output_dir", str(out_dir),
        "--task", "transcribe",
        "--fp16", "False",
        "--verbose", "False",
    ]
    if language:
        argv.extend(["--language", language])
    return argv


def _scrub(text: str) -> str:
    home = str(Path.home())
    return text.replace(home, "~")


def seconds_of(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise PspError("PSP-E009", "时间戳必须是秒数或 HH:MM:SS,mmm")
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        text = value.strip()
        match = re.fullmatch(r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})", text)
        if not match:
            raise PspError("PSP-E009", f"无法解析时间戳：{text[:40]}")
        hours, minutes, secs, millis = (int(part) for part in match.groups())
        number = hours * 3600 + minutes * 60 + secs + millis / 1000
    if number < 0:
        raise PspError("PSP-E009", "时间戳不能为负")
    return round(number, 3)


def format_timestamp(seconds: float, *, vtt: bool) -> str:
    millis = int(round(seconds * 1000))
    hours, millis = divmod(millis, 3_600_000)
    minutes, millis = divmod(millis, 60_000)
    secs, millis = divmod(millis, 1000)
    sep = "." if vtt else ","
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{sep}{millis:03d}"


def normalize_segments(raw, *, strict: bool) -> tuple[list[dict], list[str]]:
    if not isinstance(raw, list):
        raise PspError("PSP-E009", "segments 必须是数组")
    if len(raw) > MAX_CUES:
        raise PspError("PSP-E011", f"字幕条数超过 {MAX_CUES}")
    warnings: list[str] = []
    cues = []
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            raise PspError("PSP-E009", "每条字幕必须是对象")
        start = seconds_of(item.get("start"))
        end = seconds_of(item.get("end"))
        if end <= start:
            raise PspError("PSP-E009", f"第 {index} 条字幕的结束时间不晚于开始时间")
        text = item.get("text")
        if not isinstance(text, str):
            raise PspError("PSP-E009", f"第 {index} 条字幕缺少 text")
        translation = item.get("translation", item.get("text_alt"))
        if translation is not None and not isinstance(translation, str):
            raise PspError("PSP-E009", "translation 必须是字符串")
        cues.append({
            "index": index,
            "start": start,
            "end": end,
            "text": text.strip(),
            "translation": (translation or "").strip(),
        })
    for prev, nxt in zip(cues, cues[1:]):
        if nxt["start"] < prev["end"]:
            message = f"第 {prev['index']} 条与第 {nxt['index']} 条时间重叠"
            if strict:
                raise PspError("PSP-E009", message)
            warnings.append(message)
        elif nxt["start"] < prev["start"]:
            message = "字幕开始时间没有按顺序排列"
            if strict:
                raise PspError("PSP-E009", message)
            warnings.append(message)
    return cues, warnings


def render_subtitle(cues: list[dict], *, fmt: str, bilingual: bool) -> tuple[str, list[str]]:
    warnings = []
    blocks = ["WEBVTT", ""] if fmt == "vtt" else []
    for cue in cues:
        start = format_timestamp(cue["start"], vtt=fmt == "vtt")
        end = format_timestamp(cue["end"], vtt=fmt == "vtt")
        lines = [cue["text"]]
        if bilingual:
            if cue["translation"]:
                lines.append(cue["translation"])
            else:
                warnings.append(f"第 {cue['index']} 条没有译文，只写出原文")
        body = "\n".join(lines)
        if fmt == "srt":
            blocks.append(f"{cue['index']}\n{start} --> {end}\n{body}\n")
        else:
            blocks.append(f"{start} --> {end}\n{body}\n")
    return "\n".join(blocks).rstrip() + "\n", warnings


def parse_srt(text: str) -> list[dict]:
    chunks = re.split(r"\n\s*\n", text.strip())
    cues = []
    for chunk in chunks:
        lines = [line.rstrip() for line in chunk.splitlines() if line.strip()]
        if not lines:
            continue
        if lines[0].strip().upper() == "WEBVTT":
            continue
        time_at = 1 if len(lines) > 1 and "-->" in lines[1] else 0
        if time_at >= len(lines):
            continue
        match = TIME_RE.search(lines[time_at])
        if not match:
            continue
        start = seconds_of(
            f"{match.group('sh')}:{match.group('sm')}:{match.group('ss')},{match.group('sms')}"
        )
        end = seconds_of(
            f"{match.group('eh')}:{match.group('em')}:{match.group('es')},{match.group('ems')}"
        )
        body = lines[time_at + 1:]
        cues.append({
            "start": start,
            "end": end,
            "text": body[0] if body else "",
            "translation": body[1] if len(body) > 1 else "",
        })
    if not cues:
        raise PspError("PSP-E010", "字幕文本里没有可解析的时间轴")
    return cues


def polish_text(text: str, extra: list[str] | None = None) -> tuple[str, int]:
    if not isinstance(text, str):
        raise PspError("PSP-E009", "text 必须是字符串")
    if len(text) > MAX_TEXT:
        raise PspError("PSP-E011", "文本超过长度上限")
    removed = 0
    phrases = list(ZH_PHRASES)
    english = list(EN_PHRASES)
    for item in extra or []:
        if not isinstance(item, str) or not item.strip():
            raise PspError("PSP-E009", "fillers 的每一项必须是非空字符串")
        token = item.strip()
        if len(token) > 40:
            raise PspError("PSP-E011", "自定义口头禅过长")
        if token.isascii():
            english.append(token)
        else:
            phrases.append(token)
    for phrase in sorted(set(phrases), key=len, reverse=True):
        pattern = re.compile(re.escape(phrase))
        text, count = pattern.subn("", text)
        removed += count
    for phrase in sorted(set(english), key=len, reverse=True):
        pattern = re.compile(rf"\b{re.escape(phrase)}\b", re.IGNORECASE)
        text, count = pattern.subn(" ", text)
        removed += count
    text, count = re.subn(r"(^|[，。！？、\s])(?:嗯|呃){1,4}(?=$|[，。！？、\s])", r"\1", text)
    removed += count
    text, count = re.subn(r"(?i)(^|[\s,.!?])(?:um+|uh+|er+)(?=$|[\s,.!?])", r"\1", text)
    removed += count
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\s+([，。！？、,.!?])", r"\1", text)
    text = re.sub(r"([，。！？])\1+", r"\1", text)
    text = re.sub(r"^[，、,\s]+", "", text)
    return text.strip(), removed


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[。！？!?])\s*|\n+", text)
    sentences = []
    for part in parts:
        cleaned = part.strip()
        if cleaned and re.sub(r"[。！？!?\s]+", "", cleaned):
            sentences.append(cleaned)
    return sentences


def paragraphize(text: str, sentence_count: int) -> list[str]:
    sentences = split_sentences(text)
    if not sentences:
        return []
    size = max(1, sentence_count)
    return [" ".join(sentences[index:index + size]) for index in range(0, len(sentences), size)]


def polish_segments(segments: list[dict], *, gap_seconds: float, fillers: list[str] | None) -> tuple[list[dict], list[str], int]:
    cues, warnings = normalize_segments(segments, strict=False)
    removed = 0
    polished = []
    paragraphs: list[str] = []
    bucket: list[str] = []
    previous_end = None
    for cue in cues:
        text, count = polish_text(cue["text"], fillers)
        removed += count
        polished.append({**cue, "text": text})
        if previous_end is not None and cue["start"] - previous_end >= gap_seconds and bucket:
            paragraphs.append("".join(bucket).strip())
            bucket = []
        if text:
            bucket.append(text)
        previous_end = cue["end"]
    if bucket:
        paragraphs.append("".join(bucket).strip())
    return polished, [item for item in paragraphs if item], removed


def classify_sentence(sentence: str) -> str:
    if ACTION_RE.search(sentence):
        return "action"
    if QUESTION_RE.search(sentence):
        return "question"
    if DECISION_RE.search(sentence):
        return "decision"
    return "point"


def meeting_notes(text: str, *, title: str, attendees: list[str]) -> dict:
    sentences = split_sentences(text)
    grouped = {"action": [], "question": [], "decision": [], "point": []}
    for sentence in sentences:
        grouped[classify_sentence(sentence)].append(sentence)
    summary_bits = []
    if sentences:
        summary_bits.append(sentences[0])
    for item in grouped["decision"][:3]:
        if item not in summary_bits:
            summary_bits.append(item)
    summary = "".join(summary_bits[:4])
    warnings = []
    if not grouped["point"] and not grouped["decision"]:
        warnings.append("未抽出要点")
    lines = [f"# 会议纪要：{title}", ""]
    if attendees:
        lines.append("与会：" + "、".join(attendees))
        lines.append("")
    lines += ["## 摘要", summary or "（没有可抽取的句子）", "", "## 要点"]
    points = grouped["point"][:8] or ["（无）"]
    lines += [f"- {item}" for item in points]
    lines += ["", "## 待办"]
    actions = grouped["action"] or ["（无）"]
    lines += [f"- [ ] {item}" if item != "（无）" else f"- {item}" for item in actions]
    lines += ["", "## 未决问题"]
    questions = grouped["question"] or ["（无）"]
    lines += [f"- {item}" for item in questions]
    lines += ["", "## 能力边界", "本纪要由本地规则抽取，不是人工记录，也不是模型摘要。", ""]
    return {
        "title": title,
        "summary": summary,
        "points": grouped["point"][:8],
        "actions": grouped["action"],
        "questions": grouped["question"],
        "decisions": grouped["decision"],
        "markdown": "\n".join(lines),
        "warnings": warnings,
    }


def media_file(raw: str) -> tuple[Path, list[str]]:
    path = Path(raw).expanduser()
    if ".." in path.parts:
        raise PspError("PSP-E005", "拒绝目录穿越")
    path = path.resolve()
    if not path.is_file():
        raise PspError("PSP-E010", "音频或视频文件不存在")
    if path.stat().st_size > MAX_MEDIA_BYTES:
        raise PspError("PSP-E011", "媒体文件超过 512MB 上限")
    warnings = []
    if path.suffix.lower() not in MEDIA_SUFFIXES:
        warnings.append(f"扩展名 {path.suffix or '（无）'} 不在常见音视频列表内，仍按调用方给出的文件处理")
    if path.stat().st_size == 0:
        warnings.append("媒体文件是空的")
    return path, warnings


def _segments_from_whisper_json(payload: dict) -> list[dict]:
    rows = payload.get("segments") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise PspError("PSP-E010", "转写结果里没有 segments")
    cues = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        cues.append({
            "start": float(row.get("start") or 0),
            "end": float(row.get("end") or 0),
            "text": str(row.get("text") or "").strip(),
        })
    return cues


def transcribe_whisper(audio: Path, model: Path, language: str | None, cwd: Path, timeout: float) -> list[dict]:
    if audio.name.startswith("-") or model.name.startswith("-"):
        raise PspError("PSP-E009", "文件名不能以短横线开头")
    with tempfile.TemporaryDirectory(dir=cwd) as tmp:
        out_dir = Path(tmp)
        argv = whisper_argv(audio, model, out_dir, language)
        result = run_process(argv, cwd, timeout)
        if result["code"] != 0:
            raise PspError("PSP-E999", "whisper 退出失败：" + _scrub(result["stderr"])[-500:])
        produced = out_dir / f"{audio.stem}.json"
        if not produced.is_file():
            raise PspError("PSP-E010", "whisper 没有写出 JSON 字幕")
        try:
            payload = json.loads(produced.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise PspError("PSP-E010", "whisper 的 JSON 输出无法解析") from exc
        return _segments_from_whisper_json(payload)


def transcribe_faster_whisper(model_path: Path, audio: Path, language: str | None) -> list[dict]:
    module = load_faster_whisper()
    try:
        model = module.WhisperModel(
            str(model_path), device="cpu", compute_type="int8", local_files_only=True,
        )
    except TypeError as exc:
        raise PspError("PSP-E006", "当前 faster-whisper 不接受 local_files_only，已拒绝调用以免下载模型") from exc
    kwargs = {}
    if language:
        kwargs["language"] = language
    segments, _info = model.transcribe(str(audio), **kwargs)
    cues = []
    for row in segments:
        cues.append({"start": float(row.start), "end": float(row.end), "text": str(row.text).strip()})
    return cues


def missing_engine_error(selected: str | None = None) -> PspError:
    found = probe()
    if selected == "sherpa-onnx":
        state = "已探测到" if found["sherpa-onnx"]["available"] else "未探测到"
        return PspError(
            "PSP-E006",
            f"sherpa-onnx {state}。本版本不调用它，因为没有在本环境验证过的离线参数。",
            detail={"hints": INSTALL_HINTS, "probe": found},
        )
    available = [name for name, item in found.items() if item["available"] and name != "sherpa-onnx"]
    if not available:
        return PspError(
            "PSP-E006",
            "没有可用的本地转写引擎。可改用 dry_run 或 mock_cues / mock_srt。",
            detail={"hints": INSTALL_HINTS, "probe": found},
        )
    return PspError(
        "PSP-E006",
        "转写引擎已探测到，但缺少本地 model_path，或所选引擎本版本不能安全调用。",
        detail={"hints": INSTALL_HINTS, "probe": found, "available": available},
    )
