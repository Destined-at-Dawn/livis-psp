# -*- coding: utf-8 -*-
"""iter-engine 的验收用例。不执行实验。"""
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
    spec = importlib.util.spec_from_file_location("iter_caps", PLUGIN / "capabilities.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def mix(*, primary=100, direction="up", noise=0.01, guardrail=0.01, regression=0.05, cost=1, budget=5):
    return {
        "primary": {
            "name": "throughput" if direction == "up" else "latency",
            "unit": "unit",
            "direction": direction,
            "baseline": primary,
            "noise_floor": noise,
        },
        "guardrail": {
            "name": "errors",
            "unit": "ratio",
            "direction": "down",
            "baseline": guardrail,
            "max_regression": regression,
        },
        "cost": {
            "name": "usd",
            "unit": "usd",
            "direction": "down",
            "baseline": cost,
            "budget": budget,
        },
    }


class IterEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmp.name) / "迭代 目录"
        self.workspace.mkdir()
        self.mod = load()
        self.ctx = {"root": Path(self.tmp.name), "cancelled": lambda: False}

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def call(self, capability: str, **params):
        params.setdefault("workspace", str(self.workspace))
        return self.mod.handle(capability, params, self.ctx)

    def _init(self, **extra):
        payload = {
            "goal": "提高吞吐且不让错误率回退",
            "falsify_if": "主指标没有朝目标移动，或护栏回退",
            "metrics": mix(),
            "premortem": ["样本只有一次"],
            "title": "吞吐实验",
        }
        payload.update(extra)
        return self.call("iter.init-baseline", **payload)

    def _propose(self, iteration_id=None, **extra):
        payload = {
            "hypothesis": "批处理会提高吞吐",
            "impact": 8,
            "confidence": 7,
            "effort": 3,
            "prediction": 10,
            "falsify_if": "exit-alpha",
            "devil_questions": ["缓存是否被预热？"],
        }
        if iteration_id:
            payload["iteration_id"] = iteration_id
        payload.update(extra)
        return self.call("iter.propose-hypothesis", **payload)

    def test_accept_updates_baseline_and_reject_writes_ledger(self) -> None:
        created = self._init()
        iteration_id = created["data"]["iteration_id"]
        self.assertEqual(created["data"]["status"], "open")
        self.assertEqual(created["data"]["metrics"]["primary"]["baseline"], 100)
        proposed = self._propose(iteration_id)
        hypothesis = proposed["data"]["hypothesis"]
        self.assertEqual(hypothesis["id"], "H-1")
        self.assertEqual(hypothesis["ice"], round(8 * 7 / 3, 2))
        self.assertGreaterEqual(len(hypothesis["devil_questions"]), 5)
        self.assertTrue(any("证伪" in item for item in hypothesis["devil_questions"]))
        self.assertIn("缓存是否被预热？", hypothesis["devil_questions"])

        accepted = self.call(
            "iter.record-measurement",
            iteration_id=iteration_id,
            hypothesis_id="H-1",
            primary=110,
            guardrail=0.01,
            cost=1,
            sample_size=1,
        )
        self.assertEqual(accepted["data"]["decision"], "accept")
        self.assertEqual(accepted["data"]["failed_points"], [])
        self.assertEqual(accepted["data"]["baseline"]["primary"], 110)
        self.assertEqual(accepted["data"]["initial_baseline"]["primary"], 100)
        self.assertTrue(any("sample_size" in item for item in accepted["warnings"]))
        state = json.loads((self.workspace / iteration_id / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["initial_metrics"]["primary"]["baseline"], 100)
        self.assertEqual(state["metrics"]["primary"]["baseline"], 110)

        self._propose(iteration_id, hypothesis="再加一层不会更好", prediction=5, falsify_if="exit-beta")
        rejected = self.call(
            "iter.record-measurement",
            iteration_id=iteration_id,
            hypothesis_id="H-2",
            primary=110,
            guardrail=0.01,
            cost=1,
        )
        self.assertEqual(rejected["data"]["decision"], "reject")
        self.assertIn("direction", rejected["data"]["failed_points"])
        self.assertEqual(rejected["data"]["baseline"]["primary"], 110)
        self.assertEqual(rejected["data"]["exit_criterion"], "exit-beta")
        ledger = (self.workspace / iteration_id / "negative-hypotheses.md").read_text(encoding="utf-8")
        self.assertIn("exit-beta", ledger)
        self.assertIn("H-2", ledger)
        self.assertIn("reason", ledger)
        with self.assertRaises(PspError) as twice:
            self.call(
                "iter.record-measurement",
                iteration_id=iteration_id,
                hypothesis_id="H-1",
                primary=120,
                guardrail=0.01,
                cost=1,
            )
        self.assertEqual(twice.exception.code, "PSP-E009")

    def test_guardrail_cost_and_isolation(self) -> None:
        created = self._init()
        iteration_id = created["data"]["iteration_id"]
        self._propose(iteration_id)
        guardrail = self.call(
            "iter.record-measurement",
            hypothesis_id="H-1",
            primary=120,
            guardrail=0.2,
            cost=1,
        )
        self.assertEqual(guardrail["data"]["decision"], "reject")
        self.assertIn("guardrail", guardrail["data"]["failed_points"])
        self.assertEqual(guardrail["data"]["baseline"]["primary"], 100)
        self._propose(iteration_id, hypothesis="更贵的缓存")
        costly = self.call(
            "iter.record-measurement",
            hypothesis_id="H-2",
            primary=120,
            guardrail=0.01,
            cost=9,
        )
        self.assertIn("cost", costly["data"]["failed_points"])
        self._propose(iteration_id, hypothesis="同时改了两处")
        mixed = self.call(
            "iter.record-measurement",
            hypothesis_id="H-3",
            primary=120,
            guardrail=0.01,
            cost=1,
            confounds=["cache warmed"],
        )
        self.assertIn("isolation", mixed["data"]["failed_points"])
        self.assertEqual(mixed["data"]["baseline"]["primary"], 100)

    def test_soft_convergence_guardrail_drift_and_walls(self) -> None:
        created = self._init(metrics=mix(noise=0))
        iteration_id = created["data"]["iteration_id"]
        for index, measured in enumerate((101, 102, 103), start=1):
            self._propose(iteration_id, hypothesis=f"小步 {index}", prediction=1)
            decision = self.call(
                "iter.record-measurement",
                hypothesis_id=f"H-{index}",
                primary=measured,
                guardrail=0.01,
                cost=1,
            )
            self.assertEqual(decision["data"]["decision"], "accept", decision)
        soft = self.call("iter.check-convergence", iteration_id=iteration_id)
        self.assertTrue(soft["data"]["soft_convergence"])
        self.assertFalse(soft["data"]["guardrail_regression"])
        self.assertFalse(soft["data"]["structural_wall"])
        self.assertEqual(soft["data"]["status"], "converged")
        self.assertIn("soft_convergence: true", soft["data"]["markdown"])
        self.assertTrue((self.workspace / iteration_id / "iteration-report.json").is_file())
        with self.assertRaises(PspError) as closed:
            self._propose(iteration_id, hypothesis="收敛后不再加")
        self.assertEqual(closed.exception.code, "PSP-E009")

        other = Path(self.tmp.name) / "另一处"
        other.mkdir()
        moving = self.call(
            "iter.init-baseline",
            workspace=str(other),
            goal="先大后小",
            falsify_if="没有变化",
            metrics=mix(noise=0),
            premortem=["无"],
        )
        moving_id = moving["data"]["iteration_id"]
        for index, measured in enumerate((120, 121, 122), start=1):
            self.call(
                "iter.propose-hypothesis",
                workspace=str(other),
                hypothesis=f"步 {index}",
                impact=5,
                confidence=5,
                effort=5,
                prediction=1,
            )
            self.call(
                "iter.record-measurement",
                workspace=str(other),
                hypothesis_id=f"H-{index}",
                primary=measured,
                guardrail=0.01,
                cost=1,
            )
        noisy = self.call("iter.check-convergence", workspace=str(other), iteration_id=moving_id)
        self.assertFalse(noisy["data"]["soft_convergence"])
        self.assertEqual(noisy["data"]["status"], "open")

        drifted = self.call(
            "iter.init-baseline",
            goal="护栏会累积变差",
            falsify_if="护栏相对初始值回退过多",
            metrics=mix(noise=0, guardrail=0.10, regression=0.02),
            premortem=[{"risk": "错误率爬升", "likelihood": "high", "impact": "high"}],
        )
        drifted_id = drifted["data"]["iteration_id"]
        for index, (primary, guard) in enumerate(((110, 0.11), (120, 0.12), (130, 0.13)), start=1):
            self._propose(drifted_id, hypothesis=f"漂移 {index}", prediction=10)
            recorded = self.call(
                "iter.record-measurement",
                iteration_id=drifted_id,
                hypothesis_id=f"H-{index}",
                primary=primary,
                guardrail=guard,
                cost=1,
            )
            self.assertEqual(recorded["data"]["decision"], "accept", recorded)
        regression = self.call("iter.check-convergence", iteration_id=drifted_id)
        self.assertTrue(regression["data"]["guardrail_regression"])
        self.assertFalse(regression["data"]["soft_convergence"])
        self.assertEqual(regression["data"]["status"], "blocked")

        wall = self.call(
            "iter.init-baseline",
            goal="连续失败",
            falsify_if="三次都更差",
            metrics=mix(),
            premortem=["方向错了"],
        )
        wall_id = wall["data"]["iteration_id"]
        for index in range(1, 4):
            self._propose(wall_id, hypothesis=f"更差 {index}", falsify_if="exit-wall")
            self.call(
                "iter.record-measurement",
                iteration_id=wall_id,
                hypothesis_id=f"H-{index}",
                primary=90,
                guardrail=0.01,
                cost=1,
            )
        walled = self.call("iter.check-convergence", iteration_id=wall_id)
        self.assertTrue(walled["data"]["structural_wall"])
        self.assertIn("three_consecutive_rejections", walled["data"]["reasons"])
        self.assertIn("exit-wall", (self.workspace / wall_id / "negative-hypotheses.md").read_text(encoding="utf-8"))
        self.assertEqual(walled["data"]["status"], "blocked")

        bounded = self.call(
            "iter.init-baseline",
            goal="到顶",
            falsify_if="已经碰到上界",
            metrics=mix(),
            structural_bound=110,
            premortem=["上界是物理限制"],
        )
        bounded_id = bounded["data"]["iteration_id"]
        self._propose(bounded_id, hypothesis="碰到上界")
        self.call(
            "iter.record-measurement",
            iteration_id=bounded_id,
            hypothesis_id="H-1",
            primary=110,
            guardrail=0.01,
            cost=1,
        )
        hit = self.call("iter.check-convergence", iteration_id=bounded_id)
        self.assertIn("structural_bound", hit["data"]["reasons"])

        risked = self.call(
            "iter.init-baseline",
            goal="风险兑现",
            falsify_if="事前风险发生",
            metrics=mix(),
            premortem=["样本不足"],
        )
        realized = self.call(
            "iter.check-convergence",
            iteration_id=risked["data"]["iteration_id"],
            realized_risks=["R-1"],
        )
        self.assertTrue(realized["data"]["structural_wall"])
        self.assertIn("realized_risk", realized["data"]["reasons"])

    def test_error_paths(self) -> None:
        with self.assertRaises(PspError) as no_base:
            self.call("iter.check-convergence")
        self.assertEqual(no_base.exception.code, "PSP-E010")
        with self.assertRaises(PspError) as sideways:
            self._init(metrics=mix() | {"primary": {"name": "x", "unit": "u", "direction": "sideways", "baseline": 1}})
        self.assertEqual(sideways.exception.code, "PSP-E009")
        with self.assertRaises(PspError) as empty_risk:
            self._init(premortem=[])
        self.assertEqual(empty_risk.exception.code, "PSP-E009")
        with self.assertRaises(PspError) as same_name:
            bad = mix()
            bad["cost"]["name"] = bad["primary"]["name"]
            self._init(metrics=bad)
        self.assertEqual(same_name.exception.code, "PSP-E009")
        created = self._init()
        iteration_id = created["data"]["iteration_id"]
        with self.assertRaises(PspError) as zero:
            self._propose(iteration_id, prediction=0)
        self.assertEqual(zero.exception.code, "PSP-E009")
        with self.assertRaises(PspError) as flag:
            self._propose(iteration_id, impact=True)
        self.assertEqual(flag.exception.code, "PSP-E009")
        with self.assertRaises(PspError) as effort:
            self._propose(iteration_id, effort=0)
        self.assertEqual(effort.exception.code, "PSP-E009")
        self._propose(iteration_id)
        with self.assertRaises(PspError) as missing_h:
            self.call(
                "iter.record-measurement",
                hypothesis_id="H-9",
                primary=1,
                guardrail=0,
                cost=0,
            )
        self.assertEqual(missing_h.exception.code, "PSP-E010")
        with self.assertRaises(PspError) as bad_isolated:
            self.call(
                "iter.record-measurement",
                hypothesis_id="H-1",
                primary=110,
                guardrail=0.01,
                cost=1,
                isolated="yes",
            )
        self.assertEqual(bad_isolated.exception.code, "PSP-E009")
        second = self._init()
        with self.assertRaises(PspError) as many:
            self.call("iter.check-convergence")
        self.assertEqual(many.exception.code, "PSP-E009")
        with self.assertRaises(PspError) as unknown_risk:
            self.call(
                "iter.check-convergence",
                iteration_id=second["data"]["iteration_id"],
                realized_risks=["R-9"],
            )
        self.assertEqual(unknown_risk.exception.code, "PSP-E009")
        state = json.loads(
            (self.workspace / second["data"]["iteration_id"] / "state.json").read_text(encoding="utf-8")
        )
        self.assertEqual(state["status"], "open")
        foreign = self.workspace / iteration_id / "iteration-report.md"
        foreign.write_text("foreign", encoding="utf-8")
        with self.assertRaises(PspError) as owned:
            self.call("iter.check-convergence", iteration_id=iteration_id)
        self.assertEqual(owned.exception.code, "PSP-E009")
        self.assertEqual(foreign.read_text(encoding="utf-8"), "foreign")
        with self.assertRaises(PspError) as creds:
            self._init(token="nope")
        self.assertEqual(creds.exception.code, "PSP-E009")
        with self.assertRaises(PspError) as root:
            self.call(
                "iter.init-baseline",
                goal="根目录",
                falsify_if="不行",
                metrics=mix(),
                premortem=["风险"],
                workspace="/",
            )
        self.assertEqual(root.exception.code, "PSP-E005")
        with self.assertRaises(PspError) as stopped:
            self.mod.handle(
                "iter.check-convergence",
                {"workspace": str(self.workspace)},
                {"cancelled": lambda: True, "root": Path(self.tmp.name)},
            )
        self.assertEqual(stopped.exception.code, "PSP-E008")
        with self.assertRaises(PspError) as timeout:
            self.mod.handle(
                "iter.init-baseline",
                {
                    "workspace": str(self.workspace),
                    "goal": "超时",
                    "falsify_if": "超时",
                    "metrics": mix(),
                    "premortem": ["风险"],
                },
                {"cancelled": lambda: False, "deadline": 0, "root": Path(self.tmp.name)},
            )
        self.assertEqual(timeout.exception.code, "PSP-E007")
        with self.assertRaises(PspError) as unknown:
            self.call("iter.missing")
        self.assertEqual(unknown.exception.code, "PSP-E015")
        blob = self.workspace / "file"
        blob.write_text("x", encoding="utf-8")
        with self.assertRaises(PspError) as workspace_file:
            self.call(
                "iter.init-baseline",
                goal="文件",
                falsify_if="不行",
                metrics=mix(),
                premortem=["风险"],
                workspace=str(blob),
            )
        self.assertEqual(workspace_file.exception.code, "PSP-E009")

    def test_manifest_contract(self) -> None:
        manifest = json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["id"], "org.linius.iter-engine")
        self.assertEqual(manifest["author"]["name"], "Linius PSP Contributors")
        self.assertEqual(manifest["source"]["license"], "MIT")
        self.assertFalse(manifest["permissions"]["network"])
        self.assertEqual(
            [item["name"] for item in manifest["capabilities"]],
            [
                "iter.init-baseline",
                "iter.propose-hypothesis",
                "iter.record-measurement",
                "iter.check-convergence",
            ],
        )


if __name__ == "__main__":
    unittest.main()
