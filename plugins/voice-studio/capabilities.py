# -*- coding: utf-8 -*-
"""口播工作室：文件级转写、口语润色、字幕导出、会议纪要。"""
from __future__ import annotations

import time
from pathlib import Path

from psp.errors import PspError

import voice_studio_lib as lib

ENGINE_RULES = "rules"
ENGINE_SUBTITLE = "subtitle"


def handle(capability: str, params: dict, ctx: dict) -> dict:
    if not isinstance(params, dict):
        raise PspError("PSP-E009", "params 必须是对象")
    guard(ctx)
    routes = {
        "voice.transcribe": _transcribe,
        "voice.polish": _polish,
        "voice.subtitle.export": _export,
        "voice.meeting.notes": _meeting,
    }
    fn = routes.get(capability)
    if fn is None:
        raise PspError("PSP-E015", f"插件未实现能力：{capability}")
    return fn(params, ctx or {})


def guard(ctx) -> None:
    if not isinstance(ctx, dict):
        raise PspError("PSP-E009", "ctx 必须是对象")
    cancelled = ctx.get("cancelled")
    if callable(cancelled) and cancelled():
        raise PspError("PSP-E008", "请求已取消")
    deadline = ctx.get("deadline")
    if isinstance(deadline, (int, float)) and not isinstance(deadline, bool):
        if time.time() > float(deadline):
            raise PspError("PSP-E007", "已超过请求截止时间")


def _workspace(params: dict, ctx: dict) -> Path:
    root = Path(ctx.get("root") or ".").resolve()
    default = root / "var" / "voice-studio"
    raw = str(params.get("workspace") or "").strip()
    if not raw:
        default.mkdir(parents=True, exist_ok=True)
        return default
    path = Path(raw).expanduser()
    if ".." in path.parts:
        raise PspError("PSP-E005", "拒绝目录穿越")
    if not path.is_absolute():
        path = default / path
    path = path.resolve()
    if path == Path(path.anchor):
        raise PspError("PSP-E005", "拒绝把文件系统根目录当作工作目录")
    if path.exists() and not path.is_dir():
        raise PspError("PSP-E009", "workspace 必须是目录")
    if not path.exists():
        if not path.parent.is_dir():
            raise PspError("PSP-E009", "workspace 的父目录不存在")
        path.mkdir()
    return path


def _child(workspace: Path, raw: str) -> Path:
    path = Path(raw.strip())
    if not raw.strip() or path.is_absolute() or ".." in path.parts:
        raise PspError("PSP-E005", "输出路径必须是工作目录内的相对路径")
    dest = (workspace / path).resolve()
    base = workspace.resolve()
    if base not in dest.parents:
        raise PspError("PSP-E005", "输出路径越出工作目录")
    dest.parent.mkdir(parents=True, exist_ok=True)
    return dest


def _done(data: dict, engine: str, version: str, summary: str, warnings: list[str] | None = None,
          artifacts: list | None = None) -> dict:
    payload = {
        "data": data,
        "engine": engine,
        "engine_version": version,
        "warnings": list(warnings or []),
        "output_summary": summary,
    }
    if artifacts:
        payload["artifacts"] = artifacts
    return payload


def _timeout(ctx: dict) -> float:
    deadline = ctx.get("deadline")
    if isinstance(deadline, (int, float)) and not isinstance(deadline, bool):
        return max(0.1, float(deadline) - time.time())
    return 120.0


def _language(params: dict) -> str | None:
    value = params.get("language")
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not re_lang(value):
        raise PspError("PSP-E009", "language 必须是简短的语言标签")
    return value.strip()


def re_lang(value: str) -> bool:
    import re
    return bool(re.fullmatch(r"[A-Za-z]{2,8}(-[A-Za-z0-9]{2,8})?", value.strip()))


def _transcribe(params: dict, ctx: dict) -> dict:
    dry_run = bool(params.get("dry_run"))
    mock_cues = params.get("mock_cues")
    mock_srt = params.get("mock_srt")
    if mock_cues is not None and mock_srt is not None:
        raise PspError("PSP-E009", "mock_cues 与 mock_srt 只能提供一个")
    selected = str(params.get("engine") or "auto")
    if selected not in {"auto", "mock", "whisper", "faster-whisper", "sherpa-onnx"}:
        raise PspError("PSP-E009", "engine 不在可选列表内")
    warnings: list[str] = []
    artifacts = []
    media = None
    media_raw = params.get("media_path") or params.get("audio_path") or params.get("video_path")
    if media_raw:
        if not isinstance(media_raw, str):
            raise PspError("PSP-E009", "媒体路径必须是字符串")
        media, media_warnings = lib.media_file(media_raw)
        warnings.extend(media_warnings)
        artifacts.append({"role": "input", "path": str(media)})
    language = _language(params)
    found = lib.probe()

    use_mock = dry_run or selected == "mock" or mock_cues is not None or mock_srt is not None
    if use_mock:
        if mock_srt is not None:
            if not isinstance(mock_srt, str):
                raise PspError("PSP-E009", "mock_srt 必须是字符串")
            cues = lib.parse_srt(mock_srt)
        elif mock_cues is not None:
            cues, cue_warnings = lib.normalize_segments(mock_cues, strict=False)
            warnings.extend(cue_warnings)
        else:
            cues = []
            warnings.append("dry_run 没有 mock 字幕，返回空转写，不读取音频内容")
        if not media_raw and not cues and not dry_run and selected != "mock":
            raise PspError("PSP-E009", "缺少媒体文件或 mock 字幕")
        warnings.append("本次没有运行声学模型")
        text = "".join(cue["text"] for cue in cues)
        return _done(
            {
                "engine_used": "mock",
                "dry_run": dry_run or selected == "mock",
                "language": language,
                "available_engines": found,
                "segments": cues,
                "text": text,
            },
            "mock",
            "psp-voice-mock/1",
            f"mock cues={len(cues)}",
            warnings,
            artifacts,
        )

    if selected == "sherpa-onnx" or (selected == "auto" and found["sherpa-onnx"]["available"]
                                      and not found["whisper"]["available"]
                                      and not found["faster-whisper"]["available"]):
        raise lib.missing_engine_error("sherpa-onnx")

    invoke = bool(params.get("invoke"))
    model_raw = params.get("model_path")
    if not invoke or not model_raw:
        raise lib.missing_engine_error(selected if selected != "auto" else None)
    if not isinstance(model_raw, str):
        raise PspError("PSP-E009", "model_path 必须是字符串")
    model = Path(model_raw).expanduser()
    if ".." in model.parts:
        raise PspError("PSP-E005", "拒绝目录穿越")
    model = model.resolve()
    if media is None:
        raise PspError("PSP-E009", "真实转写需要 media_path")
    workspace = _workspace(params, ctx)
    prefer = selected
    if prefer == "auto":
        if found["whisper"]["available"] and model.is_file():
            prefer = "whisper"
        elif found["faster-whisper"]["available"] and model.is_dir():
            prefer = "faster-whisper"
        else:
            raise lib.missing_engine_error(None)

    if prefer == "whisper":
        if not found["whisper"]["available"]:
            raise lib.missing_engine_error("whisper")
        if not model.is_file():
            raise PspError("PSP-E006", "whisper 需要本地模型文件，本插件不下载权重",
                           detail={"hints": lib.INSTALL_HINTS})
        cues = lib.transcribe_whisper(media, model, language, workspace, _timeout(ctx))
        engine, version = "whisper", "openai-whisper-cli"
    elif prefer == "faster-whisper":
        if not found["faster-whisper"]["available"]:
            raise lib.missing_engine_error("faster-whisper")
        if not model.is_dir():
            raise PspError("PSP-E006", "faster-whisper 需要本地模型目录，且只会以 local_files_only 调用",
                           detail={"hints": lib.INSTALL_HINTS})
        cues = lib.transcribe_faster_whisper(model, media, language)
        engine, version = "faster-whisper", "faster-whisper-local"
    else:
        raise lib.missing_engine_error(prefer)

    normalized, cue_warnings = lib.normalize_segments(cues, strict=False)
    warnings.extend(cue_warnings)
    warnings.append("转写使用调用方本机已有的引擎和本地模型，插件没有发起下载")
    return _done(
        {
            "engine_used": engine,
            "dry_run": False,
            "language": language,
            "available_engines": found,
            "segments": normalized,
            "text": "".join(cue["text"] for cue in normalized),
        },
        engine,
        version,
        f"cues={len(normalized)}",
        warnings,
        artifacts,
    )


def _fillers(params: dict) -> list[str] | None:
    extra = params.get("fillers")
    if extra is None:
        return None
    if not isinstance(extra, list):
        raise PspError("PSP-E009", "fillers 必须是数组")
    return extra


def _polish(params: dict, ctx: dict) -> dict:
    guard(ctx)
    fillers = _fillers(params)
    gap = params.get("gap_seconds", 1.2)
    if isinstance(gap, bool) or not isinstance(gap, (int, float)) or gap < 0 or gap > 60:
        raise PspError("PSP-E009", "gap_seconds 必须是 0 到 60 的数值")
    paragraph_sentences = params.get("paragraph_sentences", 3)
    if isinstance(paragraph_sentences, bool) or not isinstance(paragraph_sentences, int):
        raise PspError("PSP-E009", "paragraph_sentences 必须是整数")
    if paragraph_sentences < 1 or paragraph_sentences > 20:
        raise PspError("PSP-E009", "paragraph_sentences 超出范围")
    warnings = ["润色只使用本地规则，不调用模型"]
    if params.get("segments") is not None:
        cues, paragraphs, removed = lib.polish_segments(
            params.get("segments"), gap_seconds=float(gap), fillers=fillers,
        )
        text = "\n\n".join(paragraphs)
    else:
        if "text" not in params or not isinstance(params.get("text"), str):
            raise PspError("PSP-E009", "需要 text 或 segments")
        text, removed = lib.polish_text(params["text"], fillers)
        paragraphs = lib.paragraphize(text, paragraph_sentences)
        cues = []
        if not text and params["text"].strip():
            warnings.append("润色后文本为空，口头禅表可能过宽")
    return _done(
        {"text": text, "paragraphs": paragraphs, "segments": cues, "removed_fillers": removed},
        ENGINE_RULES,
        "psp-voice-rules/1",
        f"removed={removed} paragraphs={len(paragraphs)}",
        warnings,
    )


def _export(params: dict, ctx: dict) -> dict:
    fmt = str(params.get("format") or "srt")
    if fmt not in {"srt", "vtt"}:
        raise PspError("PSP-E009", "format 只能是 srt 或 vtt")
    cues, warnings = lib.normalize_segments(params.get("segments"), strict=bool(params.get("strict")))
    bilingual = bool(params.get("bilingual"))
    content, more = lib.render_subtitle(cues, fmt=fmt, bilingual=bilingual)
    warnings.extend(more)
    output_name = ""
    if params.get("output_path"):
        dest = _child(_workspace(params, ctx), str(params.get("output_path")))
        if dest.suffix.lower() not in {".srt", ".vtt"}:
            raise PspError("PSP-E009", "字幕文件扩展名必须是 .srt 或 .vtt")
        dest.write_text(content, encoding="utf-8")
        output_name = dest.name
    return _done(
        {"format": fmt, "content": content, "cues": len(cues), "bilingual": bilingual, "output_name": output_name},
        ENGINE_SUBTITLE,
        "psp-subtitle/1",
        f"format={fmt} cues={len(cues)}",
        warnings,
    )


def _meeting(params: dict, ctx: dict) -> dict:
    if params.get("segments") is not None:
        cues, _warnings = lib.normalize_segments(params.get("segments"), strict=False)
        text = "".join(cue["text"] for cue in cues)
    else:
        text = params.get("text")
    if not isinstance(text, str) or not text.strip():
        raise PspError("PSP-E009", "需要非空 text 或 segments")
    title = params.get("title") or "未命名会议"
    if not isinstance(title, str) or not title.strip():
        raise PspError("PSP-E009", "title 必须是非空字符串")
    if len(title) > 80:
        raise PspError("PSP-E011", "title 过长")
    attendees = params.get("attendees") or []
    if not isinstance(attendees, list) or any(not isinstance(item, str) or not item.strip() for item in attendees):
        raise PspError("PSP-E009", "attendees 必须是非空字符串数组")
    if len(attendees) > 50:
        raise PspError("PSP-E011", "attendees 过多")
    notes = lib.meeting_notes(text.strip(), title=title.strip(), attendees=[item.strip() for item in attendees])
    output_name = ""
    if params.get("output_path"):
        dest = _child(_workspace(params, ctx), str(params.get("output_path")))
        if dest.suffix.lower() != ".md":
            raise PspError("PSP-E009", "纪要文件扩展名必须是 .md")
        dest.write_text(notes["markdown"], encoding="utf-8")
        output_name = dest.name
    notes["output_name"] = output_name
    warnings = notes.pop("warnings")
    return _done(notes, ENGINE_RULES, "psp-voice-rules/1", f"actions={len(notes['actions'])}", warnings)
