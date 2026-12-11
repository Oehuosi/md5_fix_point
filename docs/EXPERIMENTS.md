# 实验日志

本文件是实验的**索引与日志**。每个实验的完整设计放在
`experiments/<编号>/README.md`，这里记录状态、结论与关键数字。

**负面结果同样记录**——"周期轨不加速"这类结论和刷新纪录一样有价值。

---

## 记录约定

- 编号：`E-XXXX` 表示已得出结论的实验；`P-XXXX` 表示计划中的实验。
- 每个实验必须有：目的、假设、方法、参数、控制变量、验收标准、产物、风险。
- 原始数据在 `runs/`（不进版本库）；结论进本文；小型关键产物进 `artifacts/`。

## 产物管理

| 位置 | 内容 | 进版本库 |
|---|---|---|
| `experiments/<编号>/` | 实验定义 | 是 |
| `runs/<run-id>/` | `manifest.json`、`results.jsonl`、`checkpoint.json` | 否 |
| `artifacts/` | 小型精选产物（<1 MB） | 是 |
| `docs/EXPERIMENTS.md`（本文） | 结论 | 是 |

`md5fp ... --run-dir runs/<id>` 会自动写 `manifest.json`（Python 版本、平台、
git 提交、参数、时间），这是"可复现"的物证。

---

## 实验总览

| 编号 | 标题 | 类型 | 状态 |
|---|---|---|---|
| [E-0001](../experiments/E-0001-orbit-no-speedup/README.md) | 周期轨搜索不加速找不动点 | 理论 | 已完成 |
| [E-0002](../experiments/E-0002-birthday-not-applicable/README.md) | 生日攻击不适用于不动点 | 理论 | 已完成 |
| [E-0003](../experiments/E-0003-no-local-structure/README.md) | 局部爬山无优势 | 外部实验 | 外部完成，本地复现待做 |
| [E-0004](../experiments/E-0004-grover-not-practical/README.md) | Grover 理论平方根、实践不可行 | 理论 | 已完成 |
| [E-0005](../experiments/E-0005-record-growth-x16/README.md) | 公开纪录推进符合 ×16 模型 | 文献 + 复核 | 已完成 |
| [P-0001](../experiments/P-0001-truncated-map/README.md) | 截断映射全图统计 | 实验 | 计划中（脚本 TODO） |
| [P-0002](../experiments/P-0002-real-orbit-sampling/README.md) | 真实轨道抽样观测 | 实验 | 计划中 |
| [P-0003](../experiments/P-0003-prefix-score-distribution/README.md) | 前缀分数分布检验 | 实验 | 计划中 |
| [P-0004](../experiments/P-0004-reproduce-k10-k11/README.md) | 复现 k=10/k=11 + 吞吐标定 | 实验 | 标定完成，搜索待部署机 |
| [P-0005](../experiments/P-0005-backend-throughput/README.md) | 多后端吞吐基准 | 实验 | 计划中（依赖 Phase 2+） |

---

## 已完成（E）

### E-0001 周期轨搜索不加速

单条随机轨道撞上不动点的概率约 $2^{-64}$，总代价仍为 $2^{128}$ 量级，
且重复访问更多。周期轨的用途是 $O(1)$ 内存地观测结构，不是加速搜索。
依据：[THEORY.md §6](THEORY.md)。

### E-0002 生日攻击不适用

生日攻击找碰撞 $f(x)=f(y)$；不动点是对角线条件 $f(x)=x$，期望解只有 1 个。
结构不同，平方根加速不可迁移。依据：[THEORY.md §7](THEORY.md)。

### E-0003 局部爬山无优势（外部）

对 13 位纪录做半径 4 变异、约 2000 万样本，分数分布与几何随机基线无法区分。
纯吞吐竞赛，无局部结构。
依据：[solveathome return #5297](https://solveathome.org/projects/md5/return/5297)。

### E-0004 Grover 不实用

查询复杂度 $2^{64}$，但可逆 MD5 电路使总门数达 $2^{74}$ 量级；且不动点不存在时
无从加速。依据：[THEORY.md §9](THEORY.md)。

### E-0005 纪录推进符合 ×16 模型

12 位（2015）到 13 位（近年）间隔约十年，成本比为 16。
依据：[PRIOR_ART.md](PRIOR_ART.md)、`md5fp score` 本地复核。

---

## 计划中（P）

### P-0001 截断映射全图统计

在 $d=5,6,7$ 的完整函数图上检验 Poisson(1)、环长 $1/k$、轨道长度
$\sqrt{\pi N/2}$。$d=7$ 约 1 GiB、数分钟。**Phase 1 最有科学价值的实验。**

### P-0002 真实轨道抽样观测

100 个种子 × $10^6$ 步，记录最大前缀分数随步数的增长，与 $\log_{16}t$ 模型比较。

### P-0003 前缀分数分布检验

对 $k=1..8$ 采样，验证 $P(s\ge k)=16^{-k}$；$k\ge6$ 需注意样本量。

### P-0004 复现 k=10/k=11 并标定吞吐

**吞吐标定已完成**（2026-12-11，见下表）；完整搜索待部署机。

| 指标 | 优化前 | 优化后 |
|---|---:|---:|
| 单核 `counter` | 1.18 M/s | **1.94 M/s** |
| 单核 `splitmix` | 0.64 M/s | **0.86 M/s** |
| 8 核聚合 `counter` | — | **15.3 M/s** |

硬件：AMD Ryzen 7 7840H（8 物理核 / 16 线程）。优化提交：`[perf](search)`。
按此推算：$k=10$ 单核约 6.6 天、8 核约 20 小时；$k=11$ 8 核约 13 天。

### P-0005 多后端吞吐基准

在 x86/ARM/RISC-V/GPU 上建立"硬件 × 后端"吞吐矩阵，依赖 Phase 2+ 的后端实现。

---

## 模板

新增实验时复制 `experiments/TEMPLATE/`，并在本文总览表登记。

```
### P-XXXX 标题

- **目的**：
- **假设**：
- **方法**：参数 seed=... k=... mode=... max-trials=...
- **结果**：
- **结论**：
- **复现**：
      md5fp enumerate --k ... --seed ... --run-dir runs/P-XXXX-...
```
