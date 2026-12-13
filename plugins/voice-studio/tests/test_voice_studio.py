# -*- coding: utf-8 -*-
"""voice-studio 的验收用例。真实声学模型不在此运行。"""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

from psp.errors import PspError

PLUGIN = Path(__file__).resolve().parents[1]
ROOT = PLUGIN.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(PLUGIN))


def load():
    spec = importlib.util.spec_from_file_location("voice_studio_caps", PLUGIN / "capabilities.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class VoiceStudioTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmp.name) / "声音 目录"
        self.workspace.mkdir()
        self.mod = load()
        self.ctx = {"root": Path(self.tmp.name), "cancelled": lambda: False}
        self.lib = self.mod.lib

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def call(self, capability: str, **params):
        params.setdefault("workspace", str(self.workspace))
        return self.mod.handle(capability, params, self.ctx)

    def test_dry_run_and_missing_engine(self) -> None:
        dry = self.call("voice.transcribe", dry_run=True, mock_cues=[
            {"start": 0, "end": 1.2, "text": "嗯我们开始"},
        ])
        self.assertEqual(dry["data"]["engine_used"], "mock")
        self.assertIn("没有运行声学模型", "".join(dry["warnings"]))
        self.assertEqual(dry["engine"], "mock")
        with self.assertRaises(PspError) as missing:
            self.call("voice.transcribe", engine="auto")
        self.assertEqual(missing.exception.code, "PSP-E006")
        with self.assertRaises(PspError) as sherpa:
            self.call("voice.transcribe", engine="sherpa-onnx")
        self.assertEqual(sherpa.exception.code, "PSP-E006")
        self.assertIn("不调用", sherpa.exception.message)

    def test_whisper_argv_is_mocked(self) -> None:
        audio = self.workspace / "clip.wav"
        model = self.workspace / "local.pt"
        audio.write_bytes(b"RIFFdemo")
        model.write_bytes(b"not-a-real-model")
        seen = {}

        def fake_probe():
            return {
                "whisper": {"available": True, "kind": "binary"},
                "faster-whisper": {"available": False, "kind": "python"},
                "sherpa-onnx": {"available": False, "kind": "binary"},
            }

        def fake_run(argv, cwd, timeout):
            seen["argv"] = list(argv)
            seen["shell_was_not_used"] = True
            out = Path(argv[argv.index("--output_dir") + 1])
            payload = {"text": "你好", "segments": [{"start": 0.0, "end": 1.0, "text": " 你好 "}]}
            (out / f"{audio.stem}.json").write_text(json.dumps(payload), encoding="utf-8")
            return {"code": 0, "stdout": "", "stderr": ""}

        original_probe, original_run = self.lib.probe, self.lib.run_process
        self.lib.probe = fake_probe
        self.lib.run_process = fake_run
        try:
            result = self.call(
                "voice.transcribe", engine="whisper", invoke=True,
                model_path=str(model), media_path=str(audio), language="zh",
            )
        finally:
            self.lib.probe = original_probe
            self.lib.run_process = original_run
        self.assertEqual(result["data"]["text"], "你好")
        self.assertEqual(seen["argv"][0], "whisper")
        self.assertIn("--fp16", seen["argv"])
        self.assertNotIn("shell", seen["argv"])

    def test_faster_whisper_refuses_download(self) -> None:
        audio = self.workspace / "clip.wav"
        model = self.workspace / "model-dir"
        audio.write_bytes(b"RIFFdemo")
        model.mkdir()
        captured = {}

        class FakeModel:
            def __init__(self, path, **kwargs):
                captured["kwargs"] = kwargs
                if kwargs.get("local_files_only") is not True:
                    raise AssertionError("必须禁止下载")

            def transcribe(self, _audio, language=None):
                class Seg:
                    start = 0.0
                    end = 0.5
                    text = "本地"
                return [Seg()], None

        class FakeModule:
            WhisperModel = FakeModel

        original_probe = self.lib.probe
        original_load = self.lib.load_faster_whisper
        self.lib.probe = lambda: {
            "whisper": {"available": False, "kind": "binary"},
            "faster-whisper": {"available": True, "kind": "python"},
            "sherpa-onnx": {"available": False, "kind": "binary"},
        }
        self.lib.load_faster_whisper = lambda: FakeModule
        try:
            result = self.call(
                "voice.transcribe", engine="faster-whisper", invoke=True,
                model_path=str(model), media_path=str(audio),
            )
        finally:
            self.lib.probe = original_probe
            self.lib.load_faster_whisper = original_load
        self.assertEqual(result["data"]["engine_used"], "faster-whisper")
        self.assertTrue(captured["kwargs"]["local_files_only"])

    def test_polish_chinese_and_english(self) -> None:
        chinese = self.call("voice.polish", text="嗯就是说我们开始吧")
        self.assertIn("我们开始吧", chinese["data"]["text"])
        self.assertNotIn("就是说", chinese["data"]["text"])
        self.assertGreater(chinese["data"]["removed_fillers"], 0)
        english = self.call("voice.polish", text="um I mean the build failed")
        self.assertIn("build failed", english["data"]["text"])
        self.assertNotIn("um", english["data"]["text"].lower())
        segments = self.call("voice.polish", segments=[
            {"start": 0, "end": 1, "text": "第一句。"},
            {"start": 3, "end": 4, "text": "第二句。"},
        ], gap_seconds=1.2)
        self.assertEqual(len(segments["data"]["paragraphs"]), 2)

    def test_subtitle_bilingual_timeline_and_roundtrip(self) -> None:
        exported = self.call(
            "voice.subtitle.export", format="srt", bilingual=True, output_path="字幕 一.srt",
            segments=[
                {"start": 0, "end": 1.5, "text": "你好", "translation": "hello"},
                {"start": "00:00:02,000", "end": "00:00:03,000", "text": "再见", "translation": "bye"},
            ],
        )
        self.assertIn("hello", exported["data"]["content"])
        self.assertTrue((self.workspace / "字幕 一.srt").is_file())
        parsed = self.lib.parse_srt(exported["data"]["content"])
        self.assertEqual(parsed[0]["text"], "你好")
        self.assertEqual(parsed[0]["translation"], "hello")
        vtt = self.call("voice.subtitle.export", format="vtt", segments=[
            {"start": 0, "end": 1, "text": "甲"},
        ])
        self.assertTrue(vtt["data"]["content"].startswith("WEBVTT"))
        empty = self.call("voice.subtitle.export", segments=[])
        self.assertEqual(empty["data"]["cues"], 0)
        with self.assertRaises(PspError) as overlap:
            self.call("voice.subtitle.export", strict=True, segments=[
                {"start": 0, "end": 2, "text": "a"},
                {"start": 1, "end": 3, "text": "b"},
            ])
        self.assertEqual(overlap.exception.code, "PSP-E009")
        warned = self.call("voice.subtitle.export", segments=[
            {"start": 0, "end": 2, "text": "a"},
            {"start": 1, "end": 3, "text": "b"},
        ])
        self.assertTrue(any("重叠" in item for item in warned["warnings"]))
        with self.assertRaises(PspError) as backwards:
            self.call("voice.subtitle.export", segments=[{"start": 2, "end": 1, "text": "x"}])
        self.assertEqual(backwards.exception.code, "PSP-E009")

    def test_meeting_notes_and_guards(self) -> None:
        notes = self.call(
            "voice.meeting.notes", title="评审", attendees=["Ada"],
            text="我们决定采用方案 A。请 Ada 负责明天提交。是否还要评审？",
            output_path="纪要.md",
        )
        self.assertTrue(notes["data"]["actions"])
        self.assertTrue(notes["data"]["questions"])
        self.assertIn("决定", notes["data"]["summary"])
        self.assertTrue((self.workspace / "纪要.md").is_file())
        blank = self.call("voice.meeting.notes", text="。")
        self.assertTrue(blank["warnings"])
        with self.assertRaises(PspError) as bad:
            self.call("voice.meeting.notes", text="   ")
        self.assertEqual(bad.exception.code, "PSP-E009")
        with self.assertRaises(PspError) as traversal:
            self.call("voice.subtitle.export", output_path="../out.srt", segments=[
                {"start": 0, "end": 1, "text": "x"},
            ])
        self.assertEqual(traversal.exception.code, "PSP-E005")
        cancelled = {"root": Path(self.tmp.name), "cancelled": lambda: True}
        with self.assertRaises(PspError) as stopped:
            self.mod.handle("voice.polish", {"text": "你好"}, cancelled)
        self.assertEqual(stopped.exception.code, "PSP-E008")
        manifest = json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))
        self.assertFalse(manifest["permissions"]["network"])
        self.assertEqual(manifest["permissions"]["process"]["exec"], ["whisper"])
        modes = {row["engine"]: row["mode"] for row in manifest["provenance"]}
        self.assertEqual(modes["mock"], "reference-only")
        self.assertEqual(modes["whisper"], "api")


if __name__ == "__main__":
    unittest.main()
