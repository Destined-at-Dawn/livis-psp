# -*- coding: utf-8 -*-
"""洁净室插件的装载、健康检查与冒烟执行。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from psp.cli import main
from psp.executor import Executor
from psp.manifest import load
from psp.registry import Registry

ROOT = Path(__file__).resolve().parents[1]
PLUGINS = {
    "org.linius.learn-harness": ROOT / "plugins" / "learn-harness",
    "org.linius.voice-studio": ROOT / "plugins" / "voice-studio",
    "org.linius.blueprint-orchestrator": ROOT / "plugins" / "blueprint-orchestrator",
    "org.linius.x-bookmark-notes": ROOT / "plugins" / "x-bookmark-notes",
    "org.linius.research-engine": ROOT / "plugins" / "research-engine",
    "org.linius.iter-engine": ROOT / "plugins" / "iter-engine",
    "org.linius.wechat-digest": ROOT / "plugins" / "wechat-digest",
}


class LiniusPluginSmokeTests(unittest.TestCase):
    def test_validate_cli(self) -> None:
        for path in PLUGINS.values():
            self.assertEqual(main(["validate", str(path)]), 0, path)
            plugin = load(path)
            self.assertTrue(plugin.raw["security"]["defaultReadOnly"])
            self.assertFalse(plugin.permissions.get("network"))
            for row in plugin.raw["provenance"]:
                if row["license"] in {"AGPL-3.0", "GPL-3.0"}:
                    self.assertEqual(row["mode"], "reference-only")

    def test_install_health_and_exec(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            registry = Registry(home)
            for path in PLUGINS.values():
                registry.install(path)
            executor = Executor(registry)
            for plugin_id in PLUGINS:
                report = registry.health(plugin_id)
                self.assertTrue(report["ok"], report)
                self.assertTrue(report["platform_ok"])
            diagnose = executor.execute({
                "capability": "learn.diagnose",
                "params": {"topic": "冒烟", "mastery": 0.4},
            })
            self.assertEqual(diagnose["status"], "ok", diagnose)
            self.assertNotIn(str(home), str(diagnose["evidence"]))
            dry = executor.execute({
                "capability": "voice.transcribe",
                "params": {"dry_run": True, "mock_cues": [{"start": 0, "end": 1, "text": "你好"}]},
            })
            self.assertEqual(dry["status"], "ok", dry)
            missing = executor.execute({"capability": "voice.transcribe", "params": {}})
            self.assertEqual(missing["status"], "unsupported", missing)
            self.assertEqual(missing["error"]["code"], "PSP-E006")
            created = executor.execute({
                "capability": "blueprint.create",
                "params": {"goal": "冒烟目标", "mode": "think-through"},
            })
            self.assertEqual(created["status"], "ok", created)
            ingested = executor.execute({
                "capability": "xbookmarks.ingest",
                "params": {"items": [{
                    "tweet_id": "1",
                    "author": "ada",
                    "text": "hello",
                    "url": "https://x.com/ada/status/1",
                    "created_at": "2026-12-01T00:00:00Z",
                }]},
            })
            self.assertEqual(ingested["status"], "ok", ingested)
            self.assertEqual(ingested["data"]["inserted"], 1)
            brief = executor.execute({
                "capability": "research.create-brief",
                "params": {"research_question": "冒烟问题", "scope": "冒烟范围"},
            })
            self.assertEqual(brief["status"], "ok", brief)
            self.assertNotIn(str(home), str(brief["evidence"]))
            baseline = executor.execute({
                "capability": "iter.init-baseline",
                "params": {
                    "goal": "降低延迟",
                    "falsify_if": "主指标没有下降",
                    "metrics": {
                        "primary": {"name": "latency", "unit": "ms", "direction": "down", "baseline": 100},
                        "guardrail": {"name": "errors", "unit": "ratio", "direction": "down", "baseline": 0.01, "max_regression": 0.01},
                        "cost": {"name": "usd", "unit": "usd", "direction": "down", "baseline": 1, "budget": 2},
                    },
                    "premortem": ["样本不足"],
                },
            })
            self.assertEqual(baseline["status"], "ok", baseline)
            digest = executor.execute({
                "capability": "wechat.ingest-messages",
                "params": {"items": [{
                    "chat": "群",
                    "sender": "甲",
                    "text": "你好",
                    "sent_at": "2026-12-13T00:00:00Z",
                }]},
            })
            self.assertEqual(digest["status"], "ok", digest)
            self.assertEqual(digest["data"]["inserted"], 1)
            registry.uninstall("org.linius.learn-harness")
            self.assertNotIn("org.linius.learn-harness", {row["id"] for row in registry.rows()})
            kept = list(Path(home).rglob(".removed-*"))
            self.assertTrue(kept, "卸载应保留插件目录")


if __name__ == "__main__":
    unittest.main()
