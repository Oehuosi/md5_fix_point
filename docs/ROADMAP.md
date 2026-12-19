# 路线图

长期目标：把 MD5 自引用结构的研究做成一套**跨架构、可复现、社区可参与**的基础设施，
在把 $k$ 位自匹配纪录逐步往外推的同时，积累关于"MD5 到底像不像随机函数"的证据。

原则：**先跑通，再优化；先可复现，再求快；文档始终与仓库实际状态一致。**

**当前进度（2026-12-19）**

- Phase 0 骨架与链路：已完成；
- Phase 1 实验：P-0001 / P-0002 / P-0003 完成；P-0004 k=10、k=11 完成；
- 多后端框架骨架与 `md5fp pool` 进程级协调器：已完成；
- Phase 2 的 C/C++/Rust **标量后端与批量 ABI**：已完成；
- Phase 3 的批量化、索引评分下沉、**8 路 multi-buffer、AVX2 与 AVX-512
  （C/C++/Rust）**：已完成（裸 `index_scores` splitmix：Rust 6.44 → 13.58 M/s）；
- 搜索层整批 bookkeeping：已完成（完整搜索 `enumerate`/`walk` 达 12–13 M/s，
  与裸评分基本同速）；
- `pool --stop-on-hit` 与 worker 按时间 flush：已完成（8 worker 聚合约 91 M/s），
  k=8 / k=9 验证通过；
- Phase 4 的 **OpenCL / Rusticl**（Radeon 780M）：已完成；完整 `walk`
  约 4030 M/s、`enumerate` 3281–3877 M/s，GPU busy 90–96%；
- Phase 4 的 **Vulkan / RADV**：已完成；完整 `walk` 约 2569 M/s、
  `enumerate` 2249–2465 M/s；
- OpenCL/Vulkan 批间预取：已完成（OpenCL 16 批，`walk` 4030 M/s；Vulkan 8 批，2569 M/s）；
- CPU+GPU 并行：负面结果（同一 APU 争功耗/频率，GPU-only 最高）；
- 当前下一步：ARM NEON/SVE、RISC-V RVV 等硬件就绪后再做；
  独显机器上再评估 CPU+GPU 并行；GPU 微优化 backlog 已记入 `docs/TODO.md §1.4.5`（暂缓）。

---

## 阶段划分

### Phase 0 —— 骨架与链路（已完成）

- [x] 理论文档（`THEORY.md`）、既有工作（`PRIOR_ART.md`）、实验日志（`EXPERIMENTS.md`）
- [x] 核心库：`core` / `backends` / `search` / `checkpoint` / `results` / `cli`
- [x] 参数化、断点续跑、结构化落盘
- [x] 纯 Python 后端，零运行时依赖
- [x] 单元测试（`python -m unittest discover -s tests -t .`）

**验收**：`md5fp self-check` 通过；断点续跑与一次性运行结果一致。

### Phase 1 —— 纯 Python 验证与小规模实验（大部分完成）

- [x] 截断映射全图统计（P-0001，$d=5,6,7$，prefix/suffix/pad-to-32，含 $K=100$ 随机对照）
- [x] 真实轨道抽样（P-0002）
- [x] 前缀分数分布检验（P-0003）
- [x] 复现 $k=10$、$k=11$（P-0004）：k=10 1.138e12 次/4 分 49 秒；k=11 1.630e12 次/6 分 35 秒
- [x] 结论整理进 `EXPERIMENTS.md`

**实测吞吐**（开发机，AMD Ryzen 7 7840H + Radeon 780M）：纯 Python 单核
`counter` 1.94 M/s、8 物理核聚合 15.3 M/s；原生 AVX-512 单核约 11.7–13.1 M/s，
8 worker pool 聚合约 **91 M/s**；OpenCL/Rusticl 完整搜索约 **4.0 G/s**。
按 GPU 吞吐推算（期望值）：$k=10$ 约 4.6 分钟，$k=11$ 约 1.2 小时，$k=12$ 约 19.5 小时，$k=13$ 约
13 天；中位数约为期望的 0.69 倍。

**验收**：P-0001 / P-0002 / P-0003 完成并给出与理论模型的定量对比（已完成）；
P-0004 的 k=10 / k=11 完整搜索已在开发机 GPU 上完成。

### Phase 1.5 —— 多后端框架（横切，骨架已完成）

- [x] `Backend` 契约：`digest_hex` / 批量 / `validate` / 能力声明 / `info`
- [x] 注册表与 `auto` 确定性选择
- [x] `md5fp bench`（P-0005 框架：正确性对拍 + 单条/批量吞吐）
- [x] `walk` 可插拔后端（默认单文件零依赖，`--backend` / `--backend-module`）
- [x] `md5fp pool` 进程级多后端分片协调器（权重切区间、并发、合并、续跑）
- [x] `pool --stop-on-hit`：任一 worker 命中后终止其余 worker（k=8/k=9 已验证）
- [ ] 认证指纹（Phase 2）
- [x] 搜索层批量化（Phase 3）
- [ ] `CompositeBackend` 进程内多设备融合（Phase 3–4）
- [ ] pool 自动权重 / 失败重分配 / 动态调度（Phase 3+）

设计与待办见 [`BACKENDS.md`](BACKENDS.md)、[`TODO.md`](TODO.md)。

### Phase 2 —— 高性能标量后端（已完成主体）

- [x] C/C++/Rust 实现 MD5 核心循环，共享 C ABI 与批量 ABI，暴露为
      `native_c` / `native_cpp` / `native_rust`
- [x] 多进程 / 多线程调度：`md5fp pool` 已提供进程级分片与协调
- [x] 与 Python 后端逐字节一致性测试（`validate()` + `tests/test_native_backends.py`）
- [x] 用 `md5fp bench` 填充 `artifacts/backends.json`
- [ ] 认证指纹写入 manifest（Phase 2 收尾项）

**实测**（2,000,000 次、32 字节输入、`batch_size=4096`）：

| 后端 | 单条 M/s | 批量 M/s |
|---|---:|---:|
| native_c | 1.689 | 3.581 |
| native_cpp | 1.679 | 3.599 |
| native_rust | 1.763 | 4.033 |
| python (hashlib) | 3.126 | 3.157 |

**结论**：原生标量单调用受 ctypes FFI 与朴素实现限制，低于 OpenSSL；
批量 ABI 下 Rust 略高于 hashlib。**"≥10×" 的目标转向 Phase 3 的搜索层
批量化 + multi-buffer/SIMD**，而不是单缓冲标量本身。

### Phase 3 —— CPU 向量指令与批量化

- [x] 8 路 multi-buffer 标量（C/Rust）
- [x] x86 AVX2（C/C++），运行时 CPU 特性探测与回退
- [x] x86 AVX-512（16 路，C/C++/Rust）
- [ ] ARM NEON / SVE
- [ ] RISC-V RVV
- [x] Rust AVX2
- [ ] ARM NEON（Rust）
- [x] 搜索层与 `walk` 按批消费 `Backend.score_many` / `digest_hex_many`
- [x] 整批 bookkeeping：批内 `max/index`，仅在命中时逐项扫描
- [x] splitmix/counter 索引评分下沉到原生（`index_scores`）
- [ ] `CompositeBackend`：单进程内融合 CPU 进程池与 GPU

**验收**：各架构上向量后端相对标量后端有可测量提升；批量化结果与逐项一致。

### Phase 4 —— GPU 后端

- [ ] NVIDIA（CUDA）
- [ ] AMD（HIP / ROCm）
- [ ] Intel（oneAPI / SYCL）
- [x] OpenCL（AMD / Intel 核显 / ARM Mali）：Rusticl / Radeon 780M 已完成
- [x] Vulkan compute（跨厂商兜底）：RADV / Radeon 780M 已完成
- [ ] 单机多设备并行（`CompositeBackend` 或 pool 组合）
- [ ] GPU 微优化（OpenCL/Vulkan 剩余空间，见 `TODO.md §1.4.5`，暂缓）

**验收**：单卡吞吐达到 10–100 GH/s 量级；结果一致性测试通过。

### Phase 5 —— 分布式、社区与 NPU

- [x] 社区协作遍历账本 `campaign/`（分片 $2^{40}$、租约/心跳、结果类型、PR 校验客户端；
  见 `campaign/README.md`、`campaign/CONTRACTS.md`）
- [x] `campaign-state` 分支初始化与 GitHub Action 校验工作流（路径范围 + 状态/结果校验）
- [x] `main` / `campaign-state` 分支保护与 required check `validate`（Rulesets）
- [ ] bot 自动合并策略（方案 B 后续；当前校验通过后由维护者合并）
- [ ] 节点签名/信誉与随机重算审计自动化
- [ ] 非前缀结果类型的 GPU/CPU 内核谓词支持（如 `digest_equals_reverse`）
- [ ] 跨机器 pool 协调（共享文件或轻量网络协议；规模扩大后再考虑在线服务）
- [ ] 可公开复现的纪录提交流程
- [ ] 英文文档，面向社区
- [ ] NPU / DSA 后端（Intel NPU、AMD XDNA、Qualcomm Hexagon、Apple ANE 等）

**验收**：外部贡献者能按文档复现一条纪录并以同样格式提交；
至少一个 NPU/DSA 后端完成正确性对拍与可行性评估。

---

## 后端矩阵

| 架构 | 标量 | 向量 | GPU | NPU / DSA | 现状 |
|---|---|---|---|---|---|
| x86-64 | Python ✅ · C/C++/Rust ✅（标量 + 批量） | AVX2 / AVX-512 ✅ | OpenCL ✅ · Vulkan ✅ · CUDA/HIP/oneAPI ⏳ | Intel NPU 💤 | 标量 + AVX2 + AVX-512 + iGPU OpenCL/Vulkan 已接入 |
| ARM64 | Python ✅ · C/C++/Rust ✅（源码可移植，待实机验证） | NEON / SVE ⏳ | Mali OpenCL ⏳ | Hexagon / ANE 💤 | Python + pool 可用 |
| RISC-V | Python ✅ · C/C++/Rust ✅（源码可移植，待实机验证） | RVV ⏳ | — | 厂商专用 DSA 💤 | Python 可用 |

图例：✅ 已实现 · ⏳ 计划 · 💤 远期。

初版在所有架构上都靠 CPython + `hashlib` 运行；多后端框架与进程级 pool 已经就位，
后续是按矩阵逐层接入更快的实现。

## 设计约束（贯穿所有阶段）

1. **参数化**：搜索规模、种子、$k$ 全部来自命令行，不硬编码。
2. **可断点续跑**：检查点原子写入；续跑结果与一次性运行逐字节一致。
3. **可复现**：候选序列由 `(index, mode, seed)` 唯一确定；结果记录包含参数与代码版本。
4. **算力无关**：核心逻辑不依赖特定硬件；后端只是可替换实现。
5. **结构化落盘**：结果一律 JSONL，便于分析和整理进文档。
6. **负面结果必记录**：见 `EXPERIMENTS.md`。
7. **文档同步**：功能、接口、阶段或实验状态变化时，同步更新对应文档与
   `TODO.md` 的状态，不允许文档落后于仓库实际状态。

## 文档维护

| 变更类型 | 必须同步 |
|---|---|
| 新增/修改后端 | `BACKENDS.md`、`TODO.md`、`artifacts/backends.json` |
| 新增/修改 CLI 或入口 | `README.md`、`CLAUDE.md`、`WALK.md`（如涉及 walk） |
| campaign 协议/结果类型/流程 | `campaign/README.md`、`campaign/CONTRACTS.md`、`TODO.md`、`README.md`、`CLAUDE.md` |
| 新增实验或结论 | `EXPERIMENTS.md`、`experiments/<编号>/README.md`、`TODO.md` |
| 阶段/优先级调整 | 本文、`TODO.md` |
| 理论数值变化 | `THEORY.md`、`README.md` 结论表、`EXPERIMENTS.md` |
