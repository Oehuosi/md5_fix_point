# TODO / 路线备忘

记录**已讨论但尚未完成**的设计与工作。每条尽量写清：**做什么**、**怎么做**、
**在什么阶段做**、**当前状态**。

状态标记：✅ 已完成 · 🚧 进行中 · ⏳ 计划 · 💤 远期

阶段编号与 [`ROADMAP.md`](ROADMAP.md) 一致：

- Phase 0：骨架与链路
- Phase 1：纯 Python 验证与小规模实验
- Phase 2：C/C++/Rust 标量后端
- Phase 3：CPU 向量指令与搜索层批量化
- Phase 4：GPU 后端
- Phase 5：分布式、社区、NPU/DSA

---

## 1. 多后端框架

### 1.1 已落地

| 项 | 状态 | 说明 |
|---|---|---|
| `Backend` 契约（`digest_hex` / 批量 / `validate` / `info` / 能力声明） | ✅ | Phase 0–2 基础 |
| `md5fp bench`（P-0005 框架：正确性 + 单条/批量/index 吞吐） | ✅ | 已覆盖 CPU、OpenCL 与 Vulkan |
| `walk` 可插拔后端（默认内置零依赖） | ✅ | `--backend` / `--backend-module` |
| `md5fp pool` 进程级分片协调器 | ✅ | 见 §1.2 |
| C/C++/Rust 标量后端 + 批量 ABI | ✅ | `native_c` / `native_cpp` / `native_rust`，见 `native/README.md` |

### 1.2 `md5fp pool` 增强

已完成：按权重切区间、并发启动 `md5fp walk` 子进程、按 index 合并命中、
`--plan-only` / `--merge-only` / `--resume` / `--worker-max-trials`。

**命中即停（`--stop-on-hit`）**：给每个 worker 透传 `walk --stop-on-hit`；
协调器每 50 ms 扫描一次各 worker 的 `results.jsonl`，任一命中后向其余 worker
发送 `SIGTERM`，让它们走 `walk` 的信号处理路径保存状态。合并时若存在命中，
pool 状态记为 `completed` / `hit`，`coverage` 保留实际处理进度。

**worker 落盘策略**：pool 默认给 worker 传 `--flush-every 0 --flush-seconds 5`，
即只按时间写状态。实测默认"每 10 万次 flush"会把 8 worker 聚合吞吐从约
91 M/s 压到 56–60 M/s；按时间 flush 后恢复到约 91 M/s（8 × 11.4 M/s）。
命中结果仍由 `walk` 逐条 `fsync`，不影响 `--stop-on-hit` 的及时性。

**验证**（8 × `native_rust`，`--stop-on-hit`）：

- k=8：区间 $[0,2^{32})$，命中在 61% 覆盖处，pool 状态 `completed` / `hit`；
- k=9：区间 $[0,2^{36})$，命中在 39.9% 覆盖处，其余 7 个 worker 均保存
  `paused` / `signal`；
- 续跑：先用 `--worker-max-trials` 跑到 `partial`，再 `--resume --stop-on-hit`
  找到同一命中，合并结果一致。

后续：

| 项 | 做什么 | 怎么做 | 阶段 |
|---|---|---|---|
| 自动权重 | 按各后端实测吞吐分配区间 | 读取 `artifacts/backends.json` 或 `md5fp bench` 结果，归一化为权重 | Phase 3 |
| 失败重分配 | worker 失败后把剩余区间交给其他 worker | 读取失败 worker 的 `status.next_index`，把 `[next, end)` 追加到其他 worker 队列 | Phase 3 |
| 动态调度 | 不预设固定区间，按完成速度领任务 | 把区间切成小块（work stealing），协调器维护任务队列 | Phase 4–5 |
| 跨机器协调 | 多台设备共同跑一个 pool | 共享 plan/status/结果（文件同步或简单网络协议） | Phase 5 |
| 资源隔离 | 指定 worker 绑核/绑卡 | `taskset`、`CUDA_VISIBLE_DEVICES`、`HIP_VISIBLE_DEVICES` 等 | Phase 4 |

### 1.3 进程内组合后端 `CompositeBackend`

- **做什么**：单进程内把批次分发给 CPU 进程池、CUDA、HIP/ROCm、OpenCL 等，
  由搜索层透明使用。
- **怎么做**：实现 `Backend.score_many`，内部按吞吐权重切批次、并发提交、
  按 index 归并；CPU 子后端用进程池，GPU 用线程/流。
- **前置**：搜索层批量化（§1.4）。
- **必须解决**：批大小与背压、慢设备拖尾、检查点水位线、设备内存与上下文、
  错误降级、结果确定性。
- **阶段**：Phase 3–4。

### 1.4 搜索层与 `walk` 批量化（已完成）

- **做什么**：让 `run_enumerate` 与 `walk` 按批消费 `Backend.score_many` /
  `digest_hex_many`，而不是逐项调用。
- **怎么做**：以 `batch_size` 为单位生成候选、取回分数；批内用
  `max(scores)` / `scores.index()` 整批更新 best，仅在整批存在命中时才逐项扫描；
  `batch_size=0` 自动（支持批量的后端用 4096，否则逐项）。
  `walk` 保持单文件零依赖，批量只在后端支持时启用。
- **验收**：与逐项模式在 `trials`、`next_index`、`best_*`、`hit` 上完全一致
  （已加测试，含 `max_trials` 截断与续跑等价性）；`native_rust` 在
  `enumerate`/`walk` 上快于 `python`。
- **阶段**：Phase 3（已完成）。

**结果**（本机，见 `artifacts/backends.json`）：

| 入口 | 模式 | python | native_c | native_rust |
|---|---|---:|---:|---:|
| `enumerate` | counter | 1.95 M/s | 11.56 M/s | **12.99 M/s** |
| `enumerate` | splitmix | 0.88 M/s | 11.59 M/s | **13.00 M/s** |
| `walk` | counter | 1.91 M/s | 11.66 M/s | **13.07 M/s** |

索引评分（`index_scores`）把 splitmix/counter 的"索引 → 候选 → MD5 → 分数"
整条链路下沉到原生；整批 bookkeeping 又消除了逐项 Python 循环。搜索现在与
裸评分基本同速（Rust AVX-512 13.07 vs 13.58 M/s），相对 `python` 约 14×。
**后续**：multi-buffer 标量优化与 SIMD（x86 已完成，见 §1.4.1）。

### 1.4.1 标量核心优化（x86 部分完成）

- **已实现**：8 路 multi-buffer（C/Rust）；x86 AVX2（8 路）与 AVX-512F（16 路，
  C/C++/Rust）。
- **结果**（裸 `index_scores`，splitmix）：C scalar 5.57 → multi 8.05 →
  AVX2 10.65 → AVX-512 11.47；Rust scalar 6.44 → multi 6.99 → AVX2 12.61 →
  AVX-512 13.58。
- **验收**：所有实现与 scalar 逐字节一致；测试通过 `MD5FP_IMPL` 覆盖
  `scalar` / `multibuffer` / `avx2` / `avx512` 四条路径。
- **剩余**：ARM NEON/SVE、RISC-V RVV；
  `digest_hex` 批量路径也可接入 multi-buffer/SIMD。
- **阶段**：Phase 3（x86 部分完成）。

### 1.4.2 搜索批量 bookkeeping（已完成）

- **问题**：批量取回分数后仍在 Python 里逐项比较、更新 best/hit，完整搜索被
  限制在约 7 M/s，低于裸 `index_scores` 的 13 M/s。
- **怎么做**：整批用 `max(scores)` 求批内最优、`scores.index()` 定位；只有
  `batch_best >= target_k` 时才扫描命中偏移。`stop_on_hit` 用 `next()` 找第一个
  命中并只消费到该位置，保证 `trials`/`next_index` 与逐项模式一致。
  `enumerate` 检查点改为批次边界（跨过 `checkpoint_every` 的倍数时保存）。
- **验收**：批量与逐项结果一致、`max_trials` 精确截断、续跑与一次性运行一致
  （测试覆盖）；`enumerate` 11.5–13.0 M/s，`walk` 11.7–13.1 M/s。
- **阶段**：Phase 3（已完成）。

### 1.4.3 GPU 搜索路径优化（已完成）

- **问题**：OpenCL 初版 `index_scores` 返回 `list[int]`，1 MiB 批次仅列表转换
  就约 50 ms；即使 GPU 内核很快，完整搜索仍被限制在约 20 M/s。
- **怎么做**：
  - 返回 `bytes`（`bytes(out)` 在 C 层拷贝，约 1 ms/MiB）；
  - `preferred_batch_size` 让搜索层自动用更大的批次（当前 16 MiB）；
  - `index_scores_compact` 追加归约内核，主机只读回批内最大值；
    未命中时完全不回传整批分数；
  - 每 work-item 处理 4 个索引（`UNROLL=4`）提供 ILP；
  - `walk` 默认改为按时间 flush（0/5s），`enumerate` 在大批次下把有效检查点
    间隔放大到 256 个批次。
- **验收**：OpenCL 与 Python 逐字节一致；k=8 命中与 CPU 完全一致；
  完整 `walk` 4030 M/s、`enumerate` 3281–3877 M/s。
- **阶段**：Phase 4（已完成）。

### 1.4.4 批间流水线与 CPU+GPU 并行（已完成）

- **做什么**：
  1. OpenCL / Vulkan 都做双缓冲或 K 批预取：提交第 N+1 批后再等待第 N 批
     的最大值，隐藏主机检查/落盘时间；
  2. 用 `md5fp pool` 组合 GPU 与 CPU worker，测组合吞吐和最优权重。
- **怎么做**：
  - 搜索层增加 prefetch 深度（后端暴露 `prefetch_batches` / 异步批量接口）；
  - OpenCL 用两个命令队列或 K 组缓冲；Vulkan C shim 用多个命令缓冲/fence；
  - 命中时丢弃尚未处理的预取批次，保持 `trials`/`next_index` 语义；
  - pool 侧用实测权重（GPU 约 2–3 G/s，native_rust 约 13 M/s）。
- **验收**：吞吐高于单批最大值；命中、续跑、`max_trials` 与逐项一致。
- **结果**（OpenCL 16 批 / Vulkan 8 批预取）：
  - OpenCL 完整 `walk` 3025 → **4030 M/s**，`enumerate` 2648–2927 →
    3281–3877 M/s；GPU busy 90–96%，主机 CPU 约 7–10%。
  - Vulkan 完整 `walk` 2145 → **2569 M/s**，`enumerate` 1918–2014 →
    2249–2465 M/s；GPU busy 74–98%。
  - 命中、`max_trials`、续跑语义均已验证。
- **CPU+GPU 并行（负面结果）**：同一 APU 上 GPU-only 3817 M/s；
    +1/2/4/7 个 CPU worker 分别为 3801/3189/2718/3247 M/s。CPU 与 GPU 争
    功耗/频率，总吞吐不升反降；GPU-only 最高。
- **阶段**：Phase 4（已完成）。

### 1.4.5 GPU 后端后续优化点（暂缓，后期再评估）

**当前基线（2026-12-14/15）**

- OpenCL：完整 `walk` 4030 M/s，`enumerate` 3281–3877 M/s；GPU busy 90–96%，
  `sclk` 2.7 GHz，主机 CPU 约 7–10%，VRAM 约 11%；`UNROLL=4`、`local=64`、
  16 批预取、16 MiB 批量；裸 `compact_many` 4134–4188 M/s。
- Vulkan：完整 `walk` 2569 M/s，`enumerate` 2249–2465 M/s，约为 OpenCL 的
  65%；`UNROLL=8`、`local=256`、8 批预取、8 MiB 批量；RADV shader stats：
  VGPR 168、Subgroups/SIMD 6、6167 instructions / 8 candidates ≈ 771 条/hash。

**状态：暂缓**。先推进 k=12/13 搜索与硬件相关后端；仅在需要最后几个百分点、
或要让 Vulkan 成为无 OpenCL 环境的主路径时再回来。

#### OpenCL（预计总空间 5–8%）

| 项 | 做法 | 成本 | 预期收益 | 备注 |
|---|---|---|---|---|
| 选择性写分数 | 传 `target_k`，仅 `score >= target_k` 时写 scores；命中批再重算完整分数 | 低–中（0.5–1 天） | 1–3% | 需改内核签名与 compact API |
| packed 分数写 | 每 work-item 的 4 个分数合并为 1 个 `uint` 写 | 低（0.5 天） | 0–2% | 编译器可能已合并相邻字节写 |
| 融合归约 | score 内核内 `atomicMax` 到全局 uint，去掉第二个归约内核 | 中（1 天） | 0–1% | 当前归约已很便宜 |
| 64 位快速路径 | 索引 < 2^64 时省去 128 位加法与多余格式化 | 中（1 天） | 1–2% | 代码重复 |
| 多队列重叠 | 两个命令队列/事件，重叠下一批 score 与当前批读回 | 高（2–3 天） | 2–4% | busy 已 90–96% |
| 更深预取 | 16 → 32 批 | 低（改常量） | 约 +1% | 显存 256 → 512 MB，不划算 |
| 编译/驱动 | `-cl-std`、uniform workgroup、Mesa/LLVM 升级 | 低–中 | 0–10% 不确定 | 有回归风险 |

已排除：`UNROLL`/`local` 调参（U=4、L=64 已最优）、把 batch 增到 32 MiB
（吞吐掉到约 0.8 G/s）、Rust 主机侧重写（≈0）。

#### Vulkan（预计空间 20–30%，但可能仍低于 OpenCL）

| 项 | 做法 | 成本 | 预期收益 | 备注 |
|---|---|---|---|---|
| 降 VGPR / 提占用率 | 试 `UNROLL=6`、调 local、减少 message word 存活 | 中（1–2 天） | 5–15% | 当前 VGPR 168、6 subgroups/SIMD |
| uint32 / packed scores | 替换 `uint8_t` SSBO 或每 work-item 打包写 | 低–中（0.5–1 天） | 2–5% | 需改 GLSL 与 C shim 读回 |
| 子组/波形控制 | `VK_EXT_subgroup_size_control` 或 RADV 选项 | 中（1–2 天） | 5–15% 不确定 | 需查 RADV 支持 |
| SPIR-V pass | `spirv-opt` 寄存器压力/循环展开等 | 低（0.5 天） | 0–5% | 已用 `-O` |
| 选择性写分数 | 同 OpenCL | 低–中 | 1–3% | 需改 GLSL/C shim |

已排除：Rust/C 主机侧重写（主机只占约 3%）、Rust-GPU 重写着色器
（实验性、周期长）。

#### 通用已排除项

- CPU+GPU 并行：同一 APU 上是负面结果（详见 `BACKENDS.md §7.4`）；
- Rust 重写主机侧：0–2%，但引入 Cargo/crate 依赖；
- 为最后几个百分点升级系统 Mesa/LLVM：收益不确定、回归风险高。

### 1.5 校验策略

| 项 | 做什么 | 怎么做 | 阶段 |
|---|---|---|---|
| 开发期对拍 | 新后端必须与标准库一致 | `tests` 与 `md5fp bench` 强制 `validate()` | ✅ |
| 生产期信任 | 搜索入口默认不 validate | `enumerate`/`orbit`/`walk` 直接使用结果 | ✅ |
| 认证指纹 | 环境变化时发现回归 | manifest 记录后端版本、设备、驱动、验证时间、参考样本哈希 | Phase 2 |
| 显式校验 | 用户可要求重新对拍 | 增加 `--validate` 选项 | Phase 2 |
| 周期自检 | 长时间运行的兜底 | 每 N 小时对固定样本重算一次 | Phase 3 |

### 1.6 端侧部署

| 项 | 做什么 | 怎么做 | 阶段 |
|---|---|---|---|
| 单文件入口 | 边缘设备零依赖启动 | `walk.py` 保持仅标准库；默认内置 hashlib | ✅ |
| 外部后端模块 | 不装整包也能用加速版 | `--backend-module module:ClassName` | ✅ |
| 交叉编译 | 为 ARM/RISC-V 设备提供后端 | 按目标三元组构建 C/Rust 扩展或独立可执行文件 | Phase 2–3 |
| 离线安装包 | 无网络设备部署 | 预构建 wheel / 单文件二进制 | Phase 3 |

---

## 2. 后端矩阵

| 类别 | 后端 | 阶段 | 状态 |
|---|---|---|---|
| CPU 标量 | Python (`hashlib`) | Phase 0 | ✅ |
| CPU 标量 | C / C++ / Rust（`native_c` / `native_cpp` / `native_rust`） | Phase 2 | ✅ |
| CPU 向量 | x86 AVX2 | Phase 3 | ✅ |
| CPU 向量 | x86 AVX-512 | Phase 3 | ✅ |
| CPU 向量 | ARM NEON / SVE | Phase 3 | ⏳ |
| CPU 向量 | RISC-V RVV | Phase 3 | ⏳ |
| GPU | NVIDIA CUDA | Phase 4 | ⏳ |
| GPU | AMD HIP / ROCm | Phase 4 | ⏳ |
| GPU | Intel oneAPI / SYCL | Phase 4 | ⏳ |
| GPU | OpenCL（AMD / Intel 核显 / ARM Mali） | Phase 4 | ✅（Rusticl / 780M） |
| GPU | Vulkan compute（跨厂商兜底） | Phase 4 | ✅（RADV / 780M） |
| NPU / DSA | Intel NPU（OpenVINO） | Phase 5 | 💤 |
| NPU / DSA | AMD XDNA（Ryzen AI） | Phase 5 | 💤 |
| NPU / DSA | Qualcomm Hexagon | Phase 5 | 💤 |
| NPU / DSA | Apple ANE（CoreML） | Phase 5 | 💤 |
| NPU / DSA | 厂商专用 DSA 加速器 | Phase 5+ | 💤 |

### 2.1 当前开发机的 GPU 后端

- **硬件**：AMD Radeon 780M（Phoenix1，RDNA3 核显）；Vulkan 1.4（RADV），
  Mesa 25.2；无独立 NPU 设备。
- **OpenCL（已完成）**：安装 `mesa-opencl-icd` 使用 Rusticl；后端用 ctypes
  加载 `libOpenCL`，内核完成 counter/splitmix → MD5 → 前缀比较。
  - `index_scores` 返回 `bytes`，避免逐元素 Python 转换；
  - `index_scores_compact` 在 GPU 上归约批内最大值，未命中时不回传整批；
  - `UNROLL=4`、16 MiB 自动批量、优先级 40；
  - score 内核内做 per-workgroup max，第二个内核只归约 256 KB；
  - 16 批预取；实测完整 `walk` 4030 M/s、`enumerate` 3281–3877 M/s；
    GPU busy 90–96%，sclk 2.7 GHz。
- **Vulkan（已完成）**：GLSL 内核 `native/vulkan/md5.comp` 经
  `glslangValidator` + `spirv-opt -O` 生成 SPIR-V，嵌入 C shim；
  C shim 管理实例/设备/管线/描述符/命令缓冲。
  - 每 work-item 8 个连续候选，`local_size=256`，8 MiB 自动批量；
  - 16 批预取；`index_scores_compact` 在 workgroup 内归约，C 侧只读 group_max；
  - 实测完整 `walk` 2569 M/s、`enumerate` 2249–2465 M/s。
- **批间预取已完成**：OpenCL 使用 16 批、Vulkan 使用 8 批预取；OpenCL GPU busy
  90–96%。
- **CPU+GPU 并行是负面结果**：同一 APU 上 CPU 与 GPU 争功耗/频率，
  GPU-only（约 3.82 G/s）最高。
- **NPU**：`/dev/accel` 不存在，本机暂无可接入的 NPU/DSA。

每个后端接入流程见 [`BACKENDS.md §9`](BACKENDS.md)。

---

## 3. 实验

| 编号 | 内容 | 状态 | 后续 |
|---|---|---|---|
| E-0001 | 周期轨不加速 | ✅ | — |
| E-0002 | 生日攻击不适用 | ✅ | — |
| E-0003 | 局部爬山无优势 | ✅（外部） | 本地小规模复现 ⏳ |
| E-0004 | Grover 不实用 | ✅ | — |
| E-0005 | 纪录推进 ×16 | ✅ | 定期复查公开纪录 |
| P-0001 | 截断映射全图统计 | ✅（d=5/6/7，含 K=100 对照） | 可选：suffix/pad 在 d=7 的更多对照 |
| P-0002 | 真实轨道抽样 | ✅ | — |
| P-0003 | 前缀分数分布 | ✅ | k≥6 需更大样本 |
| P-0004 | 复现 k=10/k=11 | ✅ | k=10（4 分 49 秒）、k=11（6 分 35 秒）完成；k=12 待决定 |
| P-0005 | 多后端吞吐基准 | ✅（x86 + OpenCL + Vulkan） | 每接一个后端填入 `artifacts/backends.json` ⏳ |

新增实验请复制 `experiments/TEMPLATE/` 并在 `docs/EXPERIMENTS.md` 总览表登记。

---

## 4. 文档

| 文档 | 状态 | 后续 |
|---|---|---|
| `README.md` | ✅ | 随功能更新 |
| `docs/MD5.md` | ✅ | — |
| `docs/THEORY.md` | ✅ | 数值结论随实验更新 |
| `docs/PRIOR_ART.md` | ✅ | 定期复查纪录 |
| `docs/EXPERIMENTS.md` | ✅ | 新实验追加 |
| `docs/ROADMAP.md` | ✅ | 阶段调整时更新 |
| `docs/BACKENDS.md` | ✅ | 每接一个后端补充实现细节 |
| `docs/WALK.md` | ✅ | 后端选项已补充 |
| `docs/TODO.md`（本文） | ✅ | 完成一项就更新状态 |
| `campaign/README.md`、`campaign/CONTRACTS.md` | ✅ | 协议/结果类型/流程变化时同步 |

---

## 5. 已知决策与约束

1. **`walk.py` 必须保持单文件、仅标准库**，不得引入包内相对导入；
   多后端通过 `--backend` / `--backend-module` 可选加载。
2. **`validate()` 只在开发、`bench`、显式请求时执行**；生产搜索默认信任后端。
3. **候选序列只由 `(index, mode, seed)` 决定**；pool 的分片不得破坏可复现性。
4. **进程级分片优先于进程内组合**：先保证容错、可跨机器，再做单机多设备融合。
5. **NPU/DSA 只预留接口**，是否高效映射 MD5 需逐设备评估，不预先承诺性能。
6. **Campaign 默认值**：目录 `campaign/`（与 `src/` 同级）；分片 $2^{40}$（$2^{88}$ 个）；
   心跳 2 h、租约 6 h；状态分支 `campaign-state`；采用 PR + GitHub Action 校验
   （方案 B，校验不自动合并）；
   不预分配全空间，允许非顺序选片；`done` 不可变，结果文件只增不改。

---

## 6. 开放问题

- **pool 调度策略**：静态权重 vs 动态 work stealing，哪种在异构设备上更稳？
- **检查点水位线**：批量模式下如何定义"连续完成"的最低 index，才能安全续跑？
- **跨机器传输**：共享文件系统、对象存储还是轻量网络协议？
- **认证指纹的粒度**：按后端二进制、按驱动、还是按设备实例？
- **NPU 可行性**：哪些 NPU 暴露通用整数/位运算，能高效实现 MD5 压缩函数？
- **GPU 内核共享**：CUDA / HIP / SYCL / OpenCL 是否用同一套内核源码生成，
  还是各自维护？

---

## 7. Campaign 社区协作遍历

### 7.1 已落地（2026-12-19）

- [x] `campaign/README.md`、`campaign/CONTRACTS.md`：目标、分片几何（$2^{40}$/$2^{88}$）、
  状态/结果 schema、心跳 2 h/租约 6 h、PR 流程（方案 B）、防伪造、历史压缩、结果类型。
- [x] `campaign/protocol.py`：稀疏分片状态机（`claimed`/`done`/`released`）、租约过期
  接管并保留 `next_index`/`best`、`best` 自校验、`lowest`/`random`/显式选片、
  结果 verifier（`prefix_match`/`fixed_point`/`digest_equals_reverse` + 注册表）、
  `base -> head` 提案校验（租约冲突、进度/best 单调、done 不可变、结果只增不改）。
- [x] `campaign/tool.py`：`status`/`claim`/`heartbeat`/`release`/`finish`/`run`/`validate`；
  `run` 调用 `walk.py`，维护心跳、信号释放、结果归档，并支持 `--hook` 对接 git/PR 脚本。
- [x] `tests/test_campaign.py`：21 个用例覆盖几何、竞争、租约过期接管、释放续跑、
  结果校验、提案校验、PR 路径范围校验、`tool.py run` 端到端续跑。
- [x] **`campaign-state` 分支初始化**：基于当前代码分支创建（允许代码落后 `main`），
  含 `campaign/state/README.md`、`campaign/results/README.md`、校验工具与 workflow；
  PR 只允许修改数据目录。
- [x] **GitHub Action 校验工作流**：`.github/workflows/campaign-validate.yml` 在 PR
  指向 `campaign-state` 时检出 base（可信校验器）与 merge ref（实际合入结果，仅数据），
  运行 `validate --base-root base --head-root head`，检查整仓库路径范围、状态/结果/提案；
  只读权限、不执行 head 代码、不自动合并；同仓库 `main -> campaign-state` 代码同步 PR
  自动 `--allow-code-sync`。
- [x] `tool.py validate` 增加 `--base-root/--head-root` 整树路径范围校验，并补测试。
- [x] **分支保护与 required check**：`main` 与 `campaign-state` 的 Rulesets 已激活，
  要求 PR 合入、禁止 force push/删除、`bypass_actors` 为空；`campaign-state` 要求
  required check `validate`（GitHub Actions，`strict` 要求分支最新）。已用临时 PR
  做端到端 smoke test 验证（check 名称/通过结果确认后关闭临时 PR）。
- [x] **真实分片试点（2026-12-19）**：通过 `campaign/tool.py run --backend opencl
  --target-k 10` 完成 5 个 $2^{40}$ 分片，每个分片经独立 PR + `validate` 合并：
  - 顺序（`lowest`）：`0000000000000000000000`、`0000000000000000000001`
  - 随机（`random`）：`86e8b2f25231da31358d82`、`b7a2ce88dac356646abe05`、
    `d08e71ec33ab7d8e81b09e`
  - 结果：`campaign/state` 5 个 `done`，`campaign/results` 3 个 `prefix_match`
    （shard 1 命中 P-0004 k=10 输入 `000000000000000000000108e57e99d1` 与 k=11
    输入 `00000000000000000000017b785b7afc`；随机 shard `b7a2...` 命中
    `b7a2ce88dac356646abe0550b93f1d69`，score=10）
  - 最终 `status_report`：`done=5`、`claimed=0`、`expired=0`、`errors=[]`，
    `next_candidate` 为 shard `0000000000000000000002`
  - 追加随机试点（同日）：再完成 10 个 `random` 分片（PR #12–#21），新增 12 条
    `prefix_match` 结果；10 个分片 GPU 计算共 2694.8 s（约 44m55s），聚合吞吐
    约 4.080 G/s。累计账本：`done=15`、`prefix_match=15`、`errors=[]`，全部经
    独立 PR + `validate` 合并。
  - 继续追加 5 个 `random` 分片（PR #23–#27），新增 6 条 `prefix_match` 结果；
    GPU 计算共 1344.2 s（约 22m24s），聚合吞吐约 4.090 G/s。累计账本：
    `done=20`、`prefix_match=21`、`errors=[]`，全部经独立 PR + `validate` 合并。

### 7.2 后续（按优先级）

- [ ] **bot 自动合并**：校验 workflow 与分支保护已接入；当前仍需维护者合并 PR，
  后续评估对低风险状态更新自动合并（高分数/异常路径人工复核）。
- [ ] **历史压缩自动化**：定期快照压缩脚本与流程（当前契约 §10 已规定，工具未自动化）；
  开放 PR 清理与 tag 保留。
- [ ] **节点签名与审计自动化**：状态/结果可选 Ed25519 签名、owner 信誉、随机
  重算审计任务（GPU 单分片约 4.5 分钟）；高分数结果自动复核。
- [ ] **非前缀结果类型的谓词支持**：为 `digest_equals_reverse` 等增加 walk/CPU/GPU
  内核谓词，使全量遍历能自动发现；当前仅能发现前缀/不动点类结果。
- [ ] **在线协调服务（规模扩大后）**：若 PR 合并延迟/冲突成为瓶颈，再评估轻量服务；
  保持状态/结果 schema 不变。比特币式只追加账本/首个合法领取可借鉴，但不需要 PoW。
- [ ] **边缘长跑部署**：campaign 客户端 + 独立 `walk.py` 在 ARM/RISC-V 设备上的
  低内存、断电恢复、定时同步 hook 指南；后端懒加载/`--prefetch-batches` 控制显存。
