# P-XXXX 实验标题

- **类型**：理论 / 实验 / 外部证据
- **状态**：计划中 / 进行中 / 已完成
- **对应日志**：`docs/EXPERIMENTS.md` P-XXXX

> 复制本目录并重命名为 `P-XXXX-短名`，逐项填写，并在
> `docs/EXPERIMENTS.md` 的总览表登记。

## 目的

要回答什么问题？一句话。

## 假设（待检验）

预期结果及其依据（引用 `docs/THEORY.md` 的哪一节）。

## 方法

算法步骤，尽量写到别人能照着复现。

```bash
RUN=runs/P-XXXX-$(date -u +%Y%m%dT%H%M%SZ)
md5fp <子命令> <参数> --run-dir "$RUN"
```

## 参数

| 参数 | 计划值 | 说明 |
|---|---|---|
| `k` | | |
| `seed` | | |
| `mode` | `counter` / `splitmix` | |
| `max_trials` | | |

## 控制变量

- 变化因素：
- 固定因素：

## 预期产物

- `runs/<run-id>/manifest.json`
- `runs/<run-id>/results.jsonl`
- `artifacts/<名称>.json`（如有汇总）

## 验收标准

- 可量化的通过条件（置信区间、误差范围、覆盖数等）。

## 风险与依赖

- 依赖哪些代码 / 硬件 / 前置实验；
- 可能的失败模式与应对。

## 结果

（运行后填写，或链接到 `docs/EXPERIMENTS.md` 的对应条目）

## 结论

（一句话；负面结果同样要写）
