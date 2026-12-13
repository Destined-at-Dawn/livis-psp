# Blueprint Orchestrator

`org.linius.blueprint-orchestrator`。每张蓝图对应 `workspace` 下一个项目目录。编排顺序是：

1. 中书省规划（`blueprint.create`）
2. 门下省审议，可以通过或封驳（`blueprint.review`）
3. 尚书省更新节点状态、角色和产出路径（`blueprint.node.update`）
4. 回奏，导出 JSON、Mermaid 和报告（`blueprint.export`）

`mode`：

- `think-through`：规划、审议、归档，没有执行节点
- `delegate`：审议通过后，总负责派发，组长拆分，执行交付
- `execute`：审议通过后进入执行节点

执行、派发和回奏节点在审议通过前不能标成 running 或 done。审议节点只能走 `blueprint.review`。封驳必须写理由，并把规划退回、执行节点挡住。

## 已实现 / 未实现

**已实现**：三种模式的默认节点、依赖循环拒绝、角色约束、项目目录内的产出路径、Mermaid 与回奏 Markdown。

**未实现**：图形画布、启动其他代理、调用模型、真正去跑节点里的命令。节点是否做完，由人或宿主写入状态。

## 许可

本目录代码 MIT。blueprint 上游是 AGPL-3.0，只作 reference-only，见 `THIRD_PARTY_NOTICES.md`。
