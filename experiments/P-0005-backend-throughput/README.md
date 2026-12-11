# P-0005 多后端吞吐基准

- **类型**：实验（计划中，依赖 Phase 2+）
- **状态**：计划中，尚未运行
- **对应日志**：`docs/EXPERIMENTS.md` P-0005

## 目的

为路线图提供"硬件 × 后端"的吞吐矩阵，决定各项搜索该跑在哪里。

## 假设

- Python 标量约 1–2 M/s/核；
- C/Rust 标量应达到 10–50 M/s/核；
- CPU 向量（AVX2/NEON/RVV）再提升数倍；
- GPU 达到 10–100 GH/s 量级。

## 方法

1. 固定输入：32 字节 ASCII hex，输出 hexdigest；
2. 每个后端跑 $10^8$ 次以上，取多次中位数；
3. 在多种硬件上重复：x86（含核显）、ARM（含 Mali）、RISC-V、AMD/NVIDIA GPU。

## 参数

| 参数 | 计划值 |
|---|---|
| `trials` | $\ge10^8$ |
| `repeats` | 3 次取中位数 |
| `input` | 固定 32 字节 |

## 控制变量

- 同一台机器上比较各后端；
- 不同机器上比较同一后端，得出架构系数。

## 预期产物

- `runs/<run-id>/manifest.json`（含 CPU/GPU 型号）
- `artifacts/backends.json`：矩阵 `(硬件, 后端) -> 吞吐`

## 验收标准

- 每个后端与 `PythonBackend` 逐字节一致（正确性优先于速度）；
- 吞吐数字可复现（同一机器两次测量差异 < 10%）；
- 矩阵覆盖 `ROADMAP.md` 中列出的架构。

## 风险与依赖

- 依赖 Phase 2 的 C/Rust 后端与 Phase 3/4 的向量/GPU 后端；
- 不同 GPU 驱动的精度/吞吐差异较大，需注明版本。

## 复现

（后端实现后补充统一基准入口）

```bash
RUN=runs/P-0005-$(date -u +%Y%m%dT%H%M%SZ)
python experiments/P-0005-backend-throughput/bench.py --backend python --trials 100000000 --run-dir "$RUN"
```
