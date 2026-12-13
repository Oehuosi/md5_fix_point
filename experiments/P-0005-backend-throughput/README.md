# P-0005 多后端吞吐基准

- **类型**：实验（x86 已完成，跨架构进行中）
- **状态**：x86 的 Python/C/C++/Rust 标量、multi-buffer、AVX2、AVX-512 已测；
  Radeon 780M 的 OpenCL/Rusticl 与 Vulkan/RADV 已测；ARM/RISC-V/独显待硬件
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

## 当前结果（开发机）

硬件：AMD Ryzen 7 7840H，8 物理核 / 16 线程 + Radeon 780M（Rusticl）；
gcc 13.3.0；rustc 1.100.0。完整数据见 `artifacts/backends.json`。

| 入口 | 模式 | python | native_c | native_rust | opencl | vulkan |
|---|---|---:|---:|---:|---:|---:|
| `enumerate` | counter | 1.95 M/s | 11.56 M/s | 12.99 M/s | **3877 M/s** | 2465 M/s |
| `enumerate` | splitmix | 0.88 M/s | 11.59 M/s | 13.00 M/s | **3281 M/s** | 2249 M/s |
| `walk` | counter | 1.91 M/s | 11.66 M/s | 13.07 M/s | **4030 M/s** | 2569 M/s |

CPU 裸 `index_scores`（splitmix，10M）：C scalar 5.57 → multi-buffer 8.05 →
AVX2 10.65 → AVX-512 11.47；Rust scalar 6.44 → multi-buffer 6.99 →
AVX2 12.61 → AVX-512 13.58 M/s。

OpenCL 16 批预取：`compact_many` 约 4134 M/s，完整 `walk` 4030 M/s；
Vulkan 16 批预取：约 2645 M/s，完整 `walk` 2569 M/s。
`digest_hex` 仍委托
hashlib，故 `md5fp bench` 的单条/批量字段是 CPU 参考值，GPU 热路径看
`index` 字段（`--index-trials`）。

结论：搜索层整批 bookkeeping 后，CPU 完整搜索与裸评分基本同速；GPU
（Radeon 780M）OpenCL 完整搜索约 2.6–3.0 G/s，Vulkan 约 1.9–2.15 G/s；
OpenCL 是 8 核 CPU 聚合的约 40×，Vulkan 约 26×。CPU+GPU 并行为负面结果：
GPU-only 3817 M/s，加入 CPU worker 后总吞吐降至 3189–3801 M/s。
尚未覆盖 ARM/RISC-V，因此本实验仍标记为进行中。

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
