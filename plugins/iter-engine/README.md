# Iter Engine

`org.linius.iter-engine`。本地科学迭代，顺序是 HIMC：Hypothesize → Implement → Measure → Conclude。插件负责锁定基线、记下假设、审计测量并判断是否该停。它不跑实验，也不调用模型。

This plugin records falsifiable iterations. It does not execute the experiment.

| PSP capability | Task name | 作用 / What it does |
|---|---|---|
| `iter.init-baseline` | `init_baseline` | 锁定可证伪目标、主指标 / 护栏 / 代价，以及事前风险 |
| `iter.propose-hypothesis` | `propose_hypothesis` | 添加 `H-1`、`H-2`…，计算 ICE，并附上魔鬼代言人追问 |
| `iter.record-measurement` | `record_measurement` | 五点抗错觉审计。通过则更新基线；否则写入负假设账本 |
| `iter.check-convergence` | `check_convergence` | 检查软收敛、护栏回退、结构性撞墙，并导出迭代报告 |

状态在 `workspace`（默认 `var/iter-engine`）下的 `it_<id>/`。

## 用法 / Usage

```bash
python -m psp validate plugins/iter-engine
python -m psp install plugins/iter-engine
```

`iter.init-baseline`：

```json
{
  "goal": "提高吞吐且不让错误率回退",
  "falsify_if": "主指标没有朝目标移动，或护栏回退",
  "metrics": {
    "primary": {"name": "throughput", "unit": "rps", "direction": "up", "baseline": 100, "noise_floor": 0.01},
    "guardrail": {"name": "errors", "unit": "ratio", "direction": "down", "baseline": 0.01, "max_regression": 0.05},
    "cost": {"name": "usd", "unit": "usd", "direction": "down", "baseline": 1, "budget": 5}
  },
  "premortem": ["样本只有一次"]
}
```

`direction` 为 `up` 或 `down`。`noise_floor` 是主指标相对变化的噪声带，默认 `0.01`。护栏的 `max_regression` 是允许变差的绝对量。代价必须 `<= budget` 才算通过。

`iter.propose-hypothesis`：

```json
{
  "hypothesis": "批处理会提高吞吐",
  "impact": 8,
  "confidence": 7,
  "effort": 3,
  "prediction": 10,
  "falsify_if": "若吞吐没有至少提高 10 则本假设不成立"
}
```

`impact`、`confidence`、`effort` 是 1 到 10 的整数。ICE = Impact × Confidence / Effort。`prediction` 是朝目标方向的正改进量。返回里始终带 5 条魔鬼代言人追问，并可以再附加 `devil_questions`。

`iter.record-measurement` 需要该假设的 `primary`、`guardrail`、`cost`。五点审计全部通过才接受：

1. **direction**：主指标朝声明的方向变好
2. **magnitude**：相对变化不小于 `noise_floor`，避免把噪声写成改进
3. **guardrail**：相对当前基线的变差不超过 `max_regression`
4. **cost**：测量值不超过 `budget`
5. **isolation**：`isolated` 不为 false，且 `confounds` 为空

拒绝时，基线不变，原因和 `falsify_if` 写入 `negative-hypotheses.md` / `.json`。接受时，三维基线改成这次测量；`initial_metrics` 保持锁定时的值。

`iter.check-convergence`：

- 软收敛：最近 3 轮主指标相对变化都 `< 5%`（`delta_threshold`，默认 `0.05`）
- 护栏回退：任一轮没过护栏审计，或当前护栏相对**初始**基线的变差超过 `max_regression`
- 结构性撞墙：连续 3 次拒绝、主指标碰到 `structural_bound`，或 `realized_risks` 命中事前风险 id（`R-1`…）

软收敛把状态写成 `converged`。护栏回退或撞墙写成 `blocked`。这两种状态下不能再添加假设或记录测量；要继续就新建一次 `iter.init-baseline`。报告为 `iteration-report.md` 与 `linius.knowledge.iteration-report` JSON。

## 已实现 / 未实现

**已实现**：四项能力、基线锁定、负假设账本、三种停止条件、取消与截止时间、凭据字段拒绝。

**未实现 / Not implemented**：执行实验、调用模型、自动设计方案、把单次 `sample_size: 1` 当成重复实验。

## 许可 / License

本目录代码 MIT。见 `THIRD_PARTY_NOTICES.md`。
