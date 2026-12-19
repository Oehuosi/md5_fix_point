# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 项目性质

一个关于 **MD5 不动点 / 自引用结构**的研究型仓库。它不是"要找到不动点"的承诺，
而是一套**可复现、可断点续跑、面向多硬件后端**的研究基础设施。

- 运行时**零第三方依赖**，仅用标准库；Python **3.10+**。
- 包名 `md5fp`，仓库名 `md5_fix_point` 保持不变。
- 文档与注释用中文，标识符用英文。
- 许可证 Apache-2.0。

## 理论背景（务必先理解，否则会写出方向错误的代码）

研究对象是 32 位小写十六进制串集合 $H=\{0\text{–}9,a\text{–}f\}^{32}$（$|H|=2^{128}$）上的映射

```
f(x) = hexdigest(MD5(x.encode("ascii")))      # x 是 32 字节 ASCII 文本，不是解码后的 16 字节
```

- **不动点**：`f(x) == x`。
- **k 位自匹配**：`x` 与 `f(x)` 的公共前缀长度 `score(x) >= k`。`score == 32` 即不动点。
- 随机函数模型下：不动点个数 ~ Poisson(1)，存在概率 `1 - 1/e ≈ 63.2%`；但找到它需要
  `Θ(2^128)` 次计算。**"存在"不等于"能在现实算力下找到"**——这是本项目最核心的区分。
- 找到 k 位自匹配的期望次数是 `16^k = 2^(4k)`。每多一位，成本 ×16。
- **周期轨搜索（反复迭代 f 直到成环）不加速找不动点**，代价同为 `2^128` 量级。它的
  正当用途是 O(1) 内存地观测环长/尾长，不是"更快的搜索"。详见 `docs/THEORY.md §6`。
- 生日攻击、中间相遇均不适用；Grover 理论上给平方根加速但工程上不可行。
- 当前公开纪录：13 位（`4b43057c630442cee0f28d8cb828f2ac`），出处见 `docs/PRIOR_ART.md`。

完整的严格推导、勘误与可观测性讨论都在 `docs/THEORY.md`；改动涉及理论时先读它。
MD5 本身（定义、历史、算法、安全现状、常见误区）见 `docs/MD5.md`。

## 开发环境（必须用虚拟环境）

**不要用系统 Python 直接装包。** 本机（Ubuntu 24.04）默认缺 `ensurepip`，
需先安装 `python3-venv` 与 `python3-pip`，否则 `python3 -m venv .venv`
建出来的环境没有 pip。

```bash
# 一次性：补齐 pip 与 venv（需要 sudo）
sudo apt install -y python3-pip python3.12-venv

# 每个仓库一次：创建虚拟环境（在仓库根目录）
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

# 安装（可编辑模式 + 测试依赖）
python -m pip install -U pip
pip install -e ".[dev]"
```

`.venv/` 已在 `.gitignore` 中。每次开始工作先 `source .venv/bin/activate`。

## 常用命令

```bash
# 用公开纪录自检链路
md5fp self-check

# 运行全部测试（激活虚拟环境后）
python -m unittest discover -s tests -t .

# 未安装时也可直接跑
PYTHONPATH=src python3 -m md5fp self-check
```

CLI 子命令：

```bash
md5fp digest "hello"                                  # 任意字符串的 MD5
md5fp score <32位hex>                                 # 与自身 MD5 的公共前缀长度
md5fp enumerate --k 10 --run-dir runs/E-0006-<时间戳>   # 推荐：自动写 manifest
md5fp enumerate --k 10 --out runs/r.jsonl --checkpoint runs/cp.json
md5fp enumerate --k 10 --resume --run-dir runs/E-0006-<时间戳>
md5fp orbit --seed <32位hex> --max-steps 100000 --prefix-steps 100000
md5fp walk --start 0 --end 100000000 --target-k 8 --status status.json --results results.jsonl
md5fp bench --backend all --trials 1000000 --batch-size 4096
md5fp bench --backend opencl --index-trials 500000000
md5fp pool --start 0 --end 100000000 --target-k 8 --worker cpu:3 --worker gpu:1 --stop-on-hit --run-dir runs/pool
md5fp backends
```

原生标量后端：

```bash
python native/build.py            # 构建 C/C++/Rust/Vulkan 到 native/build/（不提交）
python native/build.py --only c   # 只构建 C
python native/build.py --only vulkan  # 需要 libvulkan-dev + glslang-tools + spirv-tools
```

关键语义：

- `enumerate --max-trials N` 中的 N 是**本次调用**的尝试上限；`--resume` 从检查点的
  `next_index` 继续，结果与一次性跑完完全一致。摘要里 `trials` 是跨续跑累计，
  `run_trials` 是本次新增。
- 候选序列由 `(index, mode, seed)` 唯一确定（`splitmix` 模式是 128 位双射，
  `counter` 模式就是索引本身），**不要**改成依赖随机状态的实现，否则破坏可复现性。
- `walk` 是面向边缘设备的单核有序遍历：counter 模式、`--end` 左闭右开、
  结果文件只记录 `score >= target_k` 的命中；`--resume` 从状态文件的
  `next_index` 继续，`trials/hits` 跨续跑累加。`walk.py` **必须保持单文件、
  仅标准库**，不得引入包内相对导入，否则无法独立部署。

## 代码结构

```
src/md5fp/
├── core.py            # 定义域、f(x)、common_prefix、prefix_score、is_fixed_point
├── backends/
│   ├── base.py        # Backend ABC：只需实现 digest_hex(data: bytes) -> str
│   ├── python.py      # hashlib 实现，所有其他后端的 golden reference
│   └── __init__.py    # 注册表 + get_backend("auto"|名称)
├── search/
│   ├── enumerate.py   # 前缀枚举：候选生成、命中判定、检查点/结果写入
│   └── orbit.py       # Brent 循环检测、轨道观测（find_cycle 接受任意 step 可调用对象）
├── checkpoint.py      # 原子写 JSON 检查点
├── results.py         # JSONL 追加写入
├── manifest.py        # 运行清单：版本/平台/git/参数，原子写入
├── bench.py           # P-0005：多后端正确性对拍与吞吐基准
├── walk.py            # 单核有序遍历（单文件、仅标准库，可独立部署）
└── cli.py             # argparse 入口
campaign/
├── README.md          # 社区协作遍历使用说明与分片参数依据
├── CONTRACTS.md       # 状态/结果 schema、租约、PR 校验、防伪造、历史压缩
├── protocol.py        # 分片状态机、结果校验器、base->head 提案校验（仅标准库）
├── tool.py            # CLI：status/claim/heartbeat/release/finish/run/validate
├── state/README.md    # 状态目录占位（真实账本在 campaign-state 分支）
└── results/README.md  # 结果目录占位
```

设计约束（改动时不要破坏）：

1. **参数化**：规模、种子、k 全部来自命令行，禁止硬编码。
2. **可断点续跑**：`checkpoint.py` 用临时文件 + `os.replace` 原子替换。
3. **可复现**：候选序列必须只由 `(index, mode, seed)` 决定。
4. **算力无关**：搜索逻辑只依赖 `Backend` 接口；新后端实现 `digest_hex` 即可。
5. **结构化落盘**：结果一律 JSONL，含 `schema`、`timestamp`、`kind`。
6. **负面结果进文档**：不写进 `docs/EXPERIMENTS.md` 的结论等于没做。

`core.f()` 默认使用 `get_backend()`；测试与高吞吐路径可显式传入 backend。

多后端设计见 `docs/BACKENDS.md`。要点：

- 新后端继承 `Backend`，**只需实现 `digest_hex`**；可选覆写
  `digest_hex_many` / `score_many` 获得批量收益；
- 必须设置 `name`/`description`/`device`/`priority`/`supports_batch`，
  并保证 `validate()` 与标准库逐字节一致；
- `auto` 按 `priority` 降序、名字升序确定性选择；
- `walk.py` 默认使用内置 hashlib（单文件零依赖）；只有显式 `--backend`
  或 `--backend-module` 时才加载外部实现。
- 原生标量后端在 `native/`（C/C++/Rust 共享一个 C ABI），用
  `python native/build.py` 构建到 `native/build/`（已忽略，不提交）。
  单调用受 ctypes FFI 限制，低于 hashlib；批量 ABI 下 Rust 略高于 hashlib。
- `enumerate` 与 `walk` 已支持批量：`--batch-size 0` 自动（优先用后端的
  `preferred_batch_size`；CPU 原生 4096，OpenCL 16 MiB，Vulkan 8 MiB；否则逐项）；批量与
  逐项结果完全一致，检查点/状态记录实际 `batch_size`。批内 bookkeeping 整批
  完成（`max`/`index`，仅在命中时逐项扫描）。
  原生后端实现 `index_scores`：直接对索引区间完成 splitmix/counter 生成 →
  MD5 → 前缀比较。GPU 后端还可实现 `index_scores_compact`：GPU 端归约批内
  最大值，未命中时不回传整批分数。
- 原生实现包含 scalar / 8 路 multi-buffer / x86 AVX2 / AVX-512，运行时按 CPU
  特性选择；`MD5FP_IMPL=scalar|multibuffer|avx2|avx512` 可强制（测试/基准用）。
  裸 `index_scores`（splitmix）约 13.58 M/s（native_rust AVX-512）；完整
  `enumerate`/`walk` 约 13 M/s，与裸评分基本同速。
- OpenCL 后端（`opencl`）用 ctypes 加载系统 `libOpenCL`，内核完成
  counter/splitmix → MD5 → 前缀比较；`index_scores` 返回 `bytes`，
  `UNROLL=4`、16 MiB 批量、16 批预取；score 内核内做 per-workgroup max。
  Radeon 780M 上完整 `walk` 约 4.0 G/s、`enumerate` 约 3.3–3.9 G/s。`digest_hex` 仍委托
  hashlib，GPU 热路径用 `md5fp bench --index-trials` 测。
- Vulkan 后端（`vulkan`）由 GLSL 内核 + C shim 组成（`native/vulkan/`），
  ctypes 加载 `libmd5fp_vulkan.so`；每 work-item 8 个候选、local_size=256，
  8 MiB 批量、8 批预取。Radeon 780M 上完整 `walk` 约 2.3–2.5 G/s、
  `enumerate` 约 2.25–2.47 G/s。构建需要 `libvulkan-dev`、`glslang-tools`、`spirv-tools`。
  优先级：`opencl`(40) > `vulkan`(39) > `native_rust`(30) > `native_c`(20) >
  `native_cpp`(15) > `python`(0)。
- 多后端并行分两层：**进程级分片优先**（多个 walk/enumerate 进程各绑一个后端
  和区间），进程内 `CompositeBackend` 后做（见 `BACKENDS.md §12`）。
  `md5fp pool` 已实现进程级协调：按权重切区间、并发运行 walk 子进程、
  按 index 合并结果；`--stop-on-hit` 在任一 worker 命中后终止其余 worker，
  合并状态记为 `completed` / `hit`，`coverage` 保留实际进度。pool 默认给
  worker 传 `--flush-every 0 --flush-seconds 5`；8 个 `native_rust` worker
  聚合实测约 91 M/s（每 10 万次 flush 会降到 56–60 M/s）。
- 当前开发机（AMD Radeon 780M）的 GPU 路线：OpenCL / Rusticl 与 Vulkan
  均已完成，批间预取也已接入；CPU+GPU 并行在同一 APU 上是负面结果
  （争功耗/频率，GPU-only 最高）。GPU 后续微优化点记在 `docs/TODO.md §1.4.5`，
  当前暂缓；ARM/RISC-V 向量后端等硬件就绪后再做。
- 未完成的设计、阶段计划与开放问题记录在 `docs/TODO.md`；完成一项就更新状态。
- `validate()` 只在开发、`bench`、显式 `--validate` 时执行；生产搜索默认信任
  后端结果，用认证指纹发现环境变化（见 `BACKENDS.md §13`）。

社区协作遍历（`campaign/`）要点：

- 顶层目录 `campaign/` 与 `src/` 同级；运行时同样零第三方依赖，不导入 `md5fp`。
- 默认分片 $2^{40}$（共 $2^{88}$ 个），心跳 2 小时、租约 6 小时；数据放在专用分支
  `campaign-state` 的 `campaign/state/` 与 `campaign/results/`，不预分配全空间，
  允许非顺序选片（`lowest` / `random` / 显式 `--shard`）。状态分支可保留代码快照
  （允许落后 `main`），但 PR 只允许修改上述两个数据目录。
- GitHub Action `.github/workflows/campaign-validate.yml` 在 PR 指向 `campaign-state`
  时，用 base 的可信校验器检查路径范围 + 状态/结果提案（只读权限、不执行 head 代码、
  不自动合并）。
- 状态每分片一个 JSON（`claimed`/`done`/`released`），租约过期可接管并保留
  `next_index`/`best`；结果每 `(type, input)` 一个不可变 JSON，必须可离线重算 MD5。
- 当前方案 B：PR + `python campaign/tool.py validate --base-dir ... --head-dir ...`
  校验（schema、状态转移、租约冲突、结果只增不改、未知类型拒绝）。
- 内置结果类型：`prefix_match`、`fixed_point`、`digest_equals_reverse`；扩展时在
  `protocol.py` 注册 verifier 并同步 `campaign/CONTRACTS.md` 与测试。现有
  `walk`/GPU 内核只计算前缀分数，非前缀谓词需要单独的内核/扫描支持。
- 测试在 `tests/test_campaign.py`；本地锁目录 `campaign/state/.locks/` 不提交。

## 实验产物管理（三级模型）

| 位置 | 内容 | 进版本库 |
|---|---|---|
| `experiments/<编号>/` | 实验定义：目的、假设、完整命令 | 是 |
| `runs/<run-id>/` | 原始产物：`manifest.json`、`results.jsonl`、`checkpoint.json` | 否 |
| `artifacts/` | 小型精选产物（<1MB）：纪录、汇总统计 | 是 |
| `docs/EXPERIMENTS.md` | 人类可读结论（含负面结果） | 是 |

- `md5fp enumerate|orbit --run-dir <目录>` 会自动创建目录、写 `manifest.json`，
  并把 out/checkpoint 默认放到该目录。新实验请优先用 `--run-dir`。
- `manifest.json` 只在不存在时写入，记录实验**初次定义**；续跑游标在 `checkpoint.json`。
- `runs/` 可随时删除；结论必须先进 `docs/EXPERIMENTS.md`。
- 新增实验：`cp -r experiments/TEMPLATE experiments/P-XXXX-短名`。

## 约定

- **文档同步（硬性要求）**：每次功能、接口、阶段或实验状态变化，必须同步更新
  受影响文档（`README.md`、`CLAUDE.md`、`docs/*`、`docs/TODO.md`）；提交前检查
  文档是否落后于代码。对应关系见 `docs/ROADMAP.md` 末尾的"文档维护"表。
- 提交信息：`[feat](scope): 描述`，例如 `[feat](search): add orbit observation`。
- 新后端必须与 `PythonBackend` 逐字节一致，并在 `tests/test_backends.py` 中加一致性用例。
- 修改 `THEORY.md` 中的数值结论时，同步更新 `README.md` 的结论表与 `EXPERIMENTS.md`。
- 不要提交 `runs/`、`*.checkpoint.json`、`results.jsonl`、`campaign/state/.locks/`
  （已在 `.gitignore`）；真实 campaign 状态/结果只提交到 `campaign-state` 分支。
