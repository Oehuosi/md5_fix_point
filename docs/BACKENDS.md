# 多后端框架设计

本文描述 `md5fp` 的多后端架构：目标、分层、后端契约、选择与校验方式，
以及两种入口（`walk` 与 `enumerate`/`orbit`）如何共用同一套后端。
当前只实现了 Python 后端，其余后端按本文的接口逐步接入。

---

## 1. 目标与非目标

**目标**

- 同一套搜索/观测逻辑可以运行在 Python、C/C++/Rust 标量、CPU 向量指令与 GPU 上；
- 支持单机多后端并行（进程级分片 / 进程内组合后端）与多机分片；
- 两种入口都保持可用：
  - `walk`：单文件、零依赖、单核、有序、可断点续跑（边缘设备）；
  - `md5fp enumerate` / `orbit`：包内常规入口；
- 提供统一的正确性对拍与吞吐基准（P-0005）；
- 新增后端不需要改搜索层，只需实现一个类并注册。

**非目标（当前阶段）**

- 暂不实现 GPU / NPU 后端与跨机器协调；
- 暂不做进程内 `CompositeBackend` 融合，单机并行先由进程级 `pool` 承担。
  （x86 标量、multi-buffer、AVX2/AVX-512 与搜索层批量均已落地。）

## 2. 分层架构

```mermaid
flowchart TB
    subgraph Entry[入口层]
        W["walk.py<br/>单文件 · 零依赖 · 可恢复"]
        C["md5fp CLI<br/>enumerate / orbit"]
        B["md5fp bench<br/>P-0005 基准"]
    end
    subgraph Core[核心层]
        S["搜索与观测<br/>候选生成 · 评分 · 检查点"]
        R["后端注册与选择<br/>registry · priority · validate"]
    end
    subgraph Backend[后端层]
        P["PythonBackend<br/>hashlib（已实现）"]
        CS["C / C++ / Rust 标量"]
        SIMD["CPU SIMD<br/>AVX2 · AVX-512 · NEON · RVV"]
        NV["NVIDIA CUDA"]
        AMD["AMD HIP / ROCm"]
        OCL["OpenCL / Vulkan<br/>Intel 核显 · Mali · AMD"]
        NPU["NPU / DSA<br/>Intel NPU · AMD XDNA · Hexagon · ANE"]
    end
    W -->|默认内置| P
    W -.->|安装 md5fp 或 --backend-module| R
    C --> S --> R
    B --> R
    R --> P
    R -.-> CS
    R -.-> SIMD
    R -.-> NV
    R -.-> AMD
    R -.-> OCL
    R -.-> NPU
```

ASCII 版本（便于纯文本环境阅读）：

```
[入口层]
  walk.py（单文件/零依赖）     md5fp enumerate/orbit      md5fp bench
        |                            |                       |
        | 默认内置                    +-----------+-----------+
        v                                        v
  PythonBackend（hashlib）              后端注册与选择（registry/priority/validate）
        ^                                        |
        |                              +---------+---------+---------+
        |                              |         |         |         |
     （可选）                       Python   C/C++/Rust  SIMD      GPU      NPU/DSA
  --backend auto / --backend-module  (已实现)  (计划)    (计划)    (计划)   (后期)
```

### 2.1 入口层

| 入口 | 定位 | 后端支持 |
|---|---|---|
| `walk.py` | 边缘设备：单核、有序、可恢复、单文件零依赖 | 默认内置 hashlib；装 `md5fp` 后可用 `--backend`，或 `--backend-module` 加载外部实现 |
| `md5fp enumerate` / `orbit` | 常规搜索与观测 | 通过注册表选择，`--backend auto|<name>` |
| `md5fp bench` | P-0005 吞吐基准 | 遍历所有可用后端，做正确性对拍与吞吐测量 |

### 2.2 核心层

- 候选生成、评分、检查点、结果落盘与具体后端无关；
- 只依赖 `Backend` 接口；
- 负责把 `(index, mode, seed)` 映射为确定的候选序列。

### 2.3 后端层

后端只回答一个问题：**给定字节串，返回 32 位小写 hexdigest**。
其余能力（批量、设备信息、优先级）都是可选的。

## 3. 后端契约

`src/md5fp/backends/base.py` 中的 `Backend`：

| 成员 | 类型 | 说明 |
|---|---|---|
| `name` | 类属性 | 唯一短名，`--backend` 用它选择 |
| `description` | 类属性 | 一句话说明 |
| `device` | 类属性 | `cpu` / `gpu` / `accelerator` |
| `priority` | 类属性 | `auto` 选择时的优先级，越大越优先 |
| `supports_batch` | 类属性 | 是否实现了真正的批量路径 |
| `is_available()` | 类方法 | 当前环境是否可用（如 GPU 存在、驱动可用） |
| `digest_hex(data)` | 抽象方法 | **唯一必须实现的方法** |
| `digest_hex_many(batch)` | 方法 | 批量摘要，默认逐项循环；向量化后端覆写 |
| `score_many(texts, k)` | 方法 | 批量算公共前缀分数；GPU 后端可把生成/摘要/比较融合 |
| `supports_index_scores` | 类属性 | 是否实现索引区间直接评分 |
| `preferred_batch_size` | 类属性 | 自动批量提示；GPU 默认 16 MiB，CPU 为 `None` |
| `index_scores(start, count, mode, seed)` | 方法 | 可选：直接对索引区间完成"生成→摘要→比较"；可返回 `list[int]` 或 `bytes` |
| `supports_index_scores_compact` | 类属性 | 是否实现 GPU 批内最大值归约 |
| `index_scores_compact(start, count, mode, seed, target_k)` | 方法 | 可选：返回 `(batch_max, scores)`；未命中时 `scores=None` |
| `prefetch_batches` | 类属性 | 批间预取深度；GPU 后端一次提交多批 |
| `index_scores_compact_many(start, count, batches, ...)` | 方法 | 可选：一次提交 K 批，返回 K 个 `(batch_max, scores)` |
| `validate(samples)` | 方法 | 与标准库 `hashlib` 逐字节对拍 |
| `info()` | 方法 | 元数据字典，供 `md5fp backends` 与 `bench` 使用 |

**新后端的硬性要求**：必须通过 `validate()`，即与 `PythonBackend` 逐字节一致。
正确性优先于速度；不一致的后端不允许进入 `auto`。

## 4. 选择、校验与回退

```
--backend auto
      │
      ▼
可用后端列表 ──按 priority 降序、名字升序──► 取第一个
      │
      ▼
实例化 ──► validate() ──失败──► 回退 Python（auto）或报错（显式指定）
```

- `auto`：确定性选择，不依赖环境随机性；
- 显式 `--backend <name>`：找不到或校验失败直接报错，避免"悄悄降级"；
- `md5fp bench` 会先对每个后端 `validate()`，把 `correct` 写进结果。

## 5. 批量协议

搜索层的性能瓶颈通常不是 MD5 本身，而是 Python 逐项调用的开销。
因此后端提供两级接口：

1. `digest_hex_many(batch)`：批量摘要，适合向量化实现；
2. `score_many(texts, target_k)`：批量"摘要 + 前缀比较"，适合 GPU 把整段
   流水线融合，减少主机-设备往返。

默认实现都以 `digest_hex` 为原子操作，行为与逐项调用完全一致。
**`enumerate` 与 `walk` 已支持按批消费**：`--batch-size 0` 自动选择
（优先使用后端的 `preferred_batch_size`；CPU 原生为 4096，OpenCL 为 16 MiB；
否则逐项）；批量与逐项在 `trials`、`next_index`、`best_*`、`hit` 上完全一致
（有测试覆盖）。批内 bookkeeping 是整批完成的（`max(scores)`/`scores.index`，
只在整批存在命中时才逐项扫描），不再对每个候选执行 Python 循环。

GPU 后端还可以实现 `index_scores_compact`：内核先把分数写入设备缓冲，再用
一个归约内核求出批内最大值，主机只读回 1 个 uint；只有 `batch_max >= target_k`
时才把整批分数搬回主机。这样常规批次完全避开 1 MiB 级的主机传输和 Python
`max()`，完整搜索才能跑到 GPU 的吞吐上限。

原生后端还实现了融合批量评分 `md5fp_scores_batch`：在 C/Rust 内直接完成
MD5 + 前缀比较，避免来回传 hex 字符串。

更进一步，原生后端实现了 `index_scores`：直接接收索引区间与模式
（`counter` / `splitmix`），在原生侧完成**候选生成 → MD5 → 前缀比较**，
只回传分数。这消除了 Python 侧 splitmix 整数运算与字符串格式化的瓶颈。

## 6. 两种入口如何使用后端

### 6.1 `walk`（边缘设备）

- 默认 `--backend python`：使用文件内置的 hashlib 实现，**不导入 md5fp**，
  因此可以单独拷贝 `walk.py` 运行；
- `--backend auto|<name>`：尝试从已安装的 `md5fp` 加载后端；
  `auto` 在未安装时回退到内置实现；
- `--backend-module module:ClassName`：加载任意提供 `digest_hex` 的对象，
  适合在设备上放一个编译好的模块（C 扩展、ctypes 包装等）。

这满足"启动与调度单文件零依赖；加速版本依赖 md5fp（或外部模块）"的分工。

### 6.2 `enumerate` / `orbit`（常规入口）

- 通过 `get_backend(name)` 从注册表取实例；
- 搜索循环按后端能力选择 `index_scores_compact` / `index_scores` /
  `score_many` / `digest_hex_many` / `digest_hex`，替换后端不需要改搜索代码；
- `--backend auto` 默认选择优先级最高的可用后端；
- `opencl`：ctypes 加载系统 `libOpenCL`，内核在设备上完成
  counter/splitmix → MD5 → 前缀比较；`digest_hex` 仍委托 hashlib，
  通用摘要接口不经过 GPU；
- `vulkan`：ctypes 加载 `native/build/libmd5fp_vulkan.so`，C shim 管理
  Vulkan 实例/设备/管线，GLSL（经 SPIR-V）内核完成同样的融合评分。

## 7. 后端矩阵与现状

| 类别 | 后端 | 状态 |
|---|---|---|
| CPU 标量 | Python (`hashlib`) | **已实现** |
| CPU 标量 | C / C++ / Rust | **已实现**（标量 + 批量 ABI） |
| CPU 向量 | x86 AVX2 / AVX-512 | **已实现**（`index_scores`） |
| CPU 向量 | ARM NEON / SVE | 计划 |
| CPU 向量 | RISC-V RVV | 计划 |
| GPU | NVIDIA CUDA | 计划 |
| GPU | **AMD HIP / ROCm** | 计划 |
| GPU | **Intel oneAPI / SYCL** | 计划 |
| GPU | OpenCL（AMD / Intel 核显 / ARM Mali） | **已实现**（Rusticl / Radeon 780M） |
| GPU | Vulkan compute（跨厂商兜底） | **已实现**（RADV / Radeon 780M） |
| NPU / DSA | Intel NPU（OpenVINO） | 后期 |
| NPU / DSA | AMD XDNA（Ryzen AI） | 后期 |
| NPU / DSA | Qualcomm Hexagon | 后期 |
| NPU / DSA | Apple ANE（CoreML） | 后期 |
| NPU / DSA | 厂商专用 DSA 加速器 | 视硬件 |

> NPU/DSA 的编程模型通常面向张量算子，MD5 这类整数哈希能否高效映射
> 需要逐设备评估；框架只要求实现 `digest_hex`/`score_many`，不限制实现方式。

### 7.1 原生后端：标量 / multi-buffer / AVX2

构建：`python native/build.py`，产物在 `native/build/`（不提交）。
C/C++/Rust 共享同一个 C ABI，Python 侧通过 `ctypes` 加载。

实现路径（运行时自动选择，可用 `MD5FP_IMPL=scalar|multibuffer|avx2|avx512` 强制）：

- **scalar**：一次处理一条消息；
- **multi-buffer**：8 路交错，填满流水线（C/Rust 都有）；
- **AVX2**：x86 上 8 路 SIMD（C/C++/Rust）；
- **AVX-512F**：x86 上 16 路 SIMD（C/C++/Rust）；
- 其余平台 / 特性不可用时回退 multi-buffer 或 scalar。

裸 `index_scores` 实测（splitmix，10,000,000 次，见
`artifacts/backends.json`）：

| 后端 | scalar | multi-buffer | AVX2 | AVX-512 |
|---|---:|---:|---:|---:|
| `native_c` | 5.57 | 8.05 | 10.65 | 11.47 |
| `native_rust` | 6.44 | 6.99 | 12.61 | **13.58** |

`digest_hex` 批量 ABI 仍以单消息实现为主；multi-buffer/AVX2 目前用于
`index_scores` 搜索热路径。

搜索路径实测：

| 入口 | 模式 | python | native_rust | native_c | opencl (780M) | vulkan (780M) |
|---|---|---:|---:|---:|---:|---:|
| `enumerate` | splitmix | 0.88 M/s | 13.00 M/s | 11.59 M/s | **3281 M/s** | 2249 M/s |
| `enumerate` | counter | 1.95 M/s | 12.99 M/s | 11.56 M/s | **3877 M/s** | 2465 M/s |
| `walk` | counter | 1.91 M/s | 13.07 M/s | 11.66 M/s | **4030 M/s** | 2569 M/s |

结论：

- 整批 bookkeeping 消除了 Python 逐项循环；CPU 完整搜索已接近裸
  `index_scores`（13.58 M/s，Rust AVX-512），相对 `python` 后端约 14×；
- OpenCL/Rusticl 在 Radeon 780M 上把完整搜索推到约 **3.3–4.0 G/s**，
  相对 8 核 CPU 聚合约 40×；
- 优先级按实测调整：`opencl`(40) > `vulkan`(39) > `native_rust`(30) >
  `native_c`(20) > `native_cpp`(15) > `python`(0)；
- Rust multi-buffer 受 LLVM 优化影响，仅略高于 scalar；Rust AVX2/AVX-512
  均略快于 C；
- 批间预取与 CPU+GPU 并行测试已完成（后者为负面结果）；后续微优化见
  `TODO.md §1.4.5`（暂缓）；ARM NEON/SVE、RISC-V RVV 等硬件就绪后再做。

### 7.2 OpenCL 后端（Radeon 780M / Rusticl）

实现要点：

- Python 侧用 ctypes 加载系统 `libOpenCL`，无第三方依赖；
- 内核一次性完成 counter/splitmix 候选生成 → 32 字节 ASCII 消息 → MD5 →
  前缀比较；`index_scores` 只回传 1 字节/索引；
- `index_scores_compact` 追加一个 256 线程的归约内核求批内最大值，
  未命中时不回传整批分数；
- 每个 work-item 处理 `UNROLL=4` 个连续索引，提供指令级并行；
- 自动批量 16 MiB；设备选择可用 `MD5FP_OPENCL_DEVICE` 指定序号；
- `digest_hex`/`digest_hex_many` 仍用 hashlib（正确性参考），
  `md5fp bench --index-trials` 单独测 GPU 热路径。

实测：

| 指标 | counter | splitmix |
|---|---:|---:|
| 裸 `index_scores`（16 MiB 批次，含整批回传） | 489 M/s | 451 M/s |
| `index_scores_compact`（16 MiB 批次） | 2531 M/s | 2791 M/s |
| `index_scores_compact_many`（16 批预取） | 4134 M/s | — |
| 完整 `walk` / `enumerate` | 4030 M/s | 3281–3877 M/s |

监控（`radeontop`）：完整搜索时 GPU busy 约 90–96%，`sclk` 2.7 GHz，
主机进程 CPU 约 10%。`UNROLL=4`、16 MiB 批次、16 批预取是当前最优组合。

归约优化：score 内核在写分数后做 workgroup 内归约，每个 group 写 1 个
uint 到 `group_max`；第二个内核只扫描约 256 KB 的 `group_max`。此前直接
重扫整批 16 MiB 分数会让归约占掉约 20% 的时间。

后续微优化项（选择性写分数、64 位快速路径、packed 写、Vulkan 降 VGPR 等）
已整理到 `docs/TODO.md §1.4.5`，当前暂缓。

### 7.3 Vulkan 后端（RADV / Radeon 780M）

实现要点：

- GLSL 计算内核 `native/vulkan/md5.comp`，`glslangValidator` 编译后用
  `spirv-opt -O` 优化，SPIR-V 以 C 数组嵌入 `native/vulkan/vulkan.c`；
- C shim 持有 Vulkan 实例、设备、命令缓冲、描述符与管线，向 Python 暴露
  `md5fp_vulkan_run` / `md5fp_vulkan_read_scores`；
- 每个 work-item 处理 **8 个连续候选**，`local_size=256`；score 内核在
  workgroup 内归约出局部最大值，C 侧只读回 `group_max` 数组；
- 自动批量 8 MiB；设备可用 `MD5FP_VULKAN_DEVICE` 指定 GPU 序号；
- 构建需要 `libvulkan-dev`、`glslang-tools`、`spirv-tools`，入口：
  `python native/build.py --only vulkan`。

实测：

| 指标 | counter | splitmix |
|---|---:|---:|
| `index_scores_compact` | 2066 M/s | 2127 M/s |
| `index_scores_compact_many`（16 批预取） | 2645 M/s | — |
| 完整 `walk` / `enumerate` | 2569 M/s | 2249–2465 M/s |

监控：GPU busy 约 74–98%（波动），主机 CPU 约 15%。预取后 Vulkan 约为
OpenCL 的 **65–70%**；同一台机器上 OpenCL 仍是首选，Vulkan 作为跨厂商兜底。
后续微优化项见 `docs/TODO.md §1.4.5`（暂缓）。


### 7.4 CPU+GPU 并行（负面结果）

用 `md5fp pool` 让 1 个 OpenCL worker 与若干 `native_rust` worker 同时跑
$10^{11}$ 次尝试，总吞吐（trials / wall time）。下表在预取深度 4 时测得
（之后 OpenCL 预取改为 16，GPU-only 约 4030 M/s；结论不变）：

| 配置 | 总吞吐 |
|---|---:|
| 仅 GPU | **3817 M/s** |
| GPU + 1 CPU | 3801 M/s |
| GPU + 2 CPU | 3189 M/s |
| GPU + 4 CPU | 2718 M/s |
| GPU + 7 CPU | 3247 M/s |

结论：这是共享功耗/频率的 APU；CPU worker 会让 GPU 降频/争内存，GPU-only
已经最高。增加 CPU worker 不会带来正收益，2 个以上明显下降。CPU+GPU 并行
更适合独显 + 多核 CPU（各自功耗独立）的机器。


## 8. 目录结构

```
src/md5fp/
├── backends/
│   ├── base.py        # Backend 契约：digest_hex / batch / validate / info
│   ├── python.py      # 已实现的基准后端
│   └── __init__.py    # 注册表、auto 选择、校验入口
├── bench.py           # P-0005：正确性 + 单条/批量吞吐
├── search/            # 与后端无关的搜索逻辑
├── walk.py            # 单文件入口（默认内置后端）
└── cli.py             # md5fp 子命令：enumerate/orbit/bench/backends/walk
```

## 9. 新增一个后端的清单

1. 新建 `backends/<name>.py`，继承 `Backend`；
2. 设置 `name` / `description` / `device` / `priority` / `supports_batch`；
3. 实现 `digest_hex`；如果支持批量，覆写 `digest_hex_many` 或 `score_many`；
4. 在 `backends/__init__.py` 注册；
5. 在 `tests/test_backends.py` 增加与 `PythonBackend` 的一致性用例；
6. 运行 `md5fp bench --backend <name>`，把 `correct` 与吞吐记录进
   `artifacts/backends.json`；
7. 在 `docs/EXPERIMENTS.md` 的 P-0005 下登记结果。

## 10. 可复现性与正确性

- `validate()` 使用确定性样本，任何环境都可重复；
- `bench` 使用固定输入集合，比较的是后端吞吐而非候选生成；
- 后端选择结果确定（优先级 + 名字排序），不会因环境不同而悄悄换实现；
- 所有吞吐结果都写入带 `manifest.json` 的 run 目录。

## 11. 后续接入顺序（建议）

1. **x86 标量 / multi-buffer / AVX2 / AVX-512**：✅ 已完成；
2. **OpenCL / Rusticl**：✅ 已完成（Radeon 780M）；
3. **Vulkan compute**：✅ 已完成（RADV）；
4. **流水线 / CPU+GPU 并行**：下一步；
5. **ARM NEON / RISC-V RVV**：硬件就绪后覆盖边缘设备；
6. **NVIDIA CUDA / AMD HIP / Intel oneAPI**：按硬件可得性推进。

每一步都先过 `validate()`，再谈吞吐。

---

## 12. 多后端并行

可以，分两个层次，建议先做进程级、再做进程内组合。

### 12.1 进程级分片（推荐先做）

每台机器上的每个设备/后端一个进程，索引空间切成互不重叠的区间：

```
协调器
 ├── worker A: --backend avx512 --start 0x0      --end 0x4000...
 ├── worker B: --backend cuda   --start 0x4000... --end 0x8000...
 └── worker C: --backend rocm   --start 0x8000... --end 0xc000...
       每个 worker 写 status.json + results.jsonl
协调器按 index 去重合并（命中天然唯一）
```

- 与现有 `walk`/`enumerate` 的 counter 分片天然契合，也可跨机器；
- 容错：某个 worker 挂了，只重跑它的区间；
- 负载均衡：按 P-0005 实测的各后端吞吐分配区间长度；
- **已实现**：`md5fp pool` 负责生成计划、并发启动 worker、按 index 合并结果。

```bash
md5fp pool --start 0 --end 100000000 --target-k 8 \
           --worker cpu:3 --worker gpu:1 --stop-on-hit \
           --run-dir runs/pool-demo

# 只生成计划 / 只合并结果 / 续跑
md5fp pool --start 0 --end 100000000 --worker cpu:3 --plan-only --run-dir runs/pool-demo
md5fp pool --merge-only --run-dir runs/pool-demo
md5fp pool --resume --stop-on-hit --run-dir runs/pool-demo
```

`--worker backend[:weight]` 可重复；缺省使用所有可用后端。每个 worker 是一个
独立的 `md5fp walk` 进程，产物在 `<run-dir>/workers/<name>/` 下。权重应按
P-0005 的实测吞吐分配：Radeon 780M 的 `opencl` 约 1 G/s，`native_rust`
单进程约 13 M/s，比例约 77:1（实际可用 `opencl:90` + 若干 `native_rust:1`）。

`--stop-on-hit` 会把 `walk --stop-on-hit` 透传给每个 worker，并由协调器每
50 ms 扫描各 worker 的 `results.jsonl`：任一 worker 写出命中后，立即向其余
worker 发送 `SIGTERM`。收到信号的 worker 会走 `walk` 的信号处理路径保存
`paused` / `signal` 状态。合并时只要存在命中，pool 状态即为
`completed` / `hit`，`coverage` 保留实际处理进度，因此可能小于 1。

pool 默认给 worker 传 `--flush-every 0 --flush-seconds 5`，即只按时间写状态。
实测 8 个 `native_rust` worker 的聚合吞吐约 **91 M/s**；若沿用每 10 万次
flush，会因 8 个进程频繁原子落盘降到约 56–60 M/s。命中结果本身逐条
`fsync`，因此降低状态频率不影响 `--stop-on-hit` 的及时性。

### 12.2 进程内组合后端（后续）

`CompositeBackend` 实现 `score_many`，把批次分发给多个子后端：

```
搜索层 ──batch──► CompositeBackend ──┬── CPU 进程池（AVX-512 / Rust）
                                     ├── CUDA
                                     ├── HIP/ROCm
                                     └── OpenCL / Vulkan
       ◄──按 index 归并──────────────┘
```

需要解决的问题：

- **批大小与背压**：设备吞吐可能差几个数量级，快设备要等慢设备；
- **拖尾**：按吞吐加权分配批大小，避免慢设备决定整批完成时间；
- **检查点水位线**：只有"连续完成"的最低 index 之前才能安全推进游标，
  避免续跑出现空洞；
- **设备内存与上下文**：GPU/NPU 各自的内存预算与驱动上下文隔离；
- **错误处理**：某设备失败时降级到剩余设备，并记录；
- **确定性**：结果按 index 归并，与单后端完全一致。

结论：进程级分片先落地；`CompositeBackend` 等搜索层支持批处理后再做
（与 §5 的分阶段一致）。

### 12.3 `walk` 的定位

`walk` 保持单进程、单核、单后端；多后端并行通过"多开几个 `walk` 进程，
各绑一个后端和区间"实现，不破坏单文件零依赖的设计。

---

## 13. 校验策略：开发期对拍，生产期信任

`validate()` 是**开发/集成阶段**的门槛，不是每次运行的固定开销。

- **开发期**：`tests` 与 `md5fp bench` 强制 `validate()`；新后端必须与
  `PythonBackend` 逐字节一致；
- **GPU 特殊项**：OpenCL 的 `digest_hex` 委托 hashlib，因此 `validate()`
  只覆盖通用接口；`index_scores`/`index_scores_compact` 另有
  `tests/test_opencl_backend.py` 与 CPU 逐项对拍（含 counter/splitmix、
  64 位边界、定义域末端）；
- **生产期**：搜索入口（`enumerate`/`orbit`/`walk`）默认**不**调用
  `validate()`，直接使用后端结果；
- **认证指纹**：首次认证后，在 manifest 中记录后端名、版本、设备、驱动版本、
  验证时间、参考样本哈希；
- **重新验证的触发条件**：后端二进制或驱动变化、指纹不匹配、显式
  `--validate`、CI；
- **可选**：长时间运行时每隔 N 小时对固定样本做一次轻量自检。

这样既避免每次运行都付出对拍成本，又能在环境变化时发现回归。
