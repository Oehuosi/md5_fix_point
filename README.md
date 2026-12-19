# md5_fix_point

> 存不存在一个字符串，它的 MD5 就是它自己？

这个问题目前没有答案。按随机函数模型，它有约 **63.2%** 的概率存在至少一个；但要把它**找出来**，需要大约 $2^{128}$ 次 MD5 计算——以今天全部算力来看，这不可能。

本项目不是"我们打算找到它"，而是：**把这个不可能的问题变成一套可观测、可复现、可持续推进的实验。**

---

## 问题

MD5 的输出天然是 32 位小写十六进制串。因此把定义域限制在这个集合上

$$
H=\{0\text{–}9,a\text{–}f\}^{32},\qquad |H|=16^{32}=2^{128}
$$

定义映射

$$
f:H\to H,\qquad f(x)=\mathrm{hexdigest}\big(\mathrm{MD5}(\mathrm{ascii}(x))\big)
$$

问：**是否存在 $x$ 使 $f(x)=x$？**

更一般地，可以研究"匹配前 $k$ 个十六进制字符"的弱化版本。记

$$
s(x)=\text{“}x\text{ 与 }f(x)\text{ 的公共前缀长度”}\in[0,32]
$$

$s(x)=32$ 就是不动点；$s(x)\ge k$ 是可以在现实中搜索的目标。

## 我们已经知道的

| 结论 | 说明 |
|---|---|
| 不动点期望个数 = 1 | 随机函数模型下，个数服从 $\mathrm{Poisson}(1)$，故 $P(\text{至少一个})=1-e^{-1}\approx 63.2\%$ |
| 找不动点需要 $\sim 2^{128}$ 次 MD5 | 周期轨搜索、生日攻击、中间相遇都无法降低这个量级 |
| 找 $k$ 位匹配需要 $\sim 2^{4k}$ 次 MD5 | 每多一位十六进制字符，成本 ×16 |
| 当前公开纪录：**13 位** | `4b43057c630442cee0f28d8cb828f2ac` → `4b43057c630443e…` |
| 12 位纪录来自 2015 年 | `54db1011d76dc70a0a9df3ff3e0b390f` |
| 没有"局部爬山"可利用 | 有研究对 13 位纪录做 2000 万次邻域变异，结果与随机基线一致 |

推导细节、为什么没有捷径、以及这些结论的适用边界，见 **[docs/THEORY.md](docs/THEORY.md)**。
外部既有工作与公开纪录的出处见 **[docs/PRIOR_ART.md](docs/PRIOR_ART.md)**。

## 这个仓库是什么

一套围绕上述问题的**研究基础设施**，由四部分组成：

1. **理论**（`docs/THEORY.md`）——把"存在性 / 可计算性 / 可找到性"讲清楚，纠正常见的混淆。
2. **可复现实验**（`src/md5fp/`）——参数化、可断点续跑、结果结构化落盘的搜索与观测工具。
3. **实验日志**（`docs/EXPERIMENTS.md`）——记录做过的实验，**尤其是负面结果**。"周期轨不加速"这类结论和正面纪录一样有价值。
4. **多后端路线**（`docs/ROADMAP.md`）——初版纯 Python 跑通链路，逐步走向 C/Rust、CPU 向量指令与 GPU，目标是在 ARM、RISC-V、x86 与各类 GPU 上都能跑。

如果你第一次接触 MD5，先读 **[docs/MD5.md](docs/MD5.md)**：它从定义、历史、
算法细节讲到安全现状，以及 MD5 为什么恰好是这个问题合适的舞台。

## 快速开始

需要 Python 3.10+，运行时零第三方依赖。

```bash
# 1) 若缺少 pip 或 venv
sudo apt install -y python3-pip python3.12-venv

# 2) 在仓库根目录创建并激活虚拟环境
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

# 3) 以可编辑模式安装（含测试依赖）
python -m pip install -U pip
pip install -e ".[dev]"

# 4) 自检
md5fp self-check
```

之后每次进入项目先 `source .venv/bin/activate`，退出用 `deactivate`。
`.venv/` 已被 `.gitignore` 忽略。

```bash
# 观测一个种子的迭代结构与沿途最大前缀
md5fp orbit --seed 54db1011d76dc70a0a9df3ff3e0b390f --max-steps 100000

# 搜索 k 位自匹配，结果与进度都落盘
md5fp enumerate --k 10 --out runs/enum.jsonl --checkpoint runs/cp.json

# 中断后继续（与一次性跑完逐字节一致）
md5fp enumerate --k 10 --resume --checkpoint runs/cp.json

# 校验某个串的成绩
md5fp score 4b43057c630442cee0f28d8cb828f2ac
```

运行测试：

```bash
python -m unittest discover -s tests -t .
```

## 实验产物管理

项目采用三级模型，避免原始数据和结论混在一起：

| 位置 | 内容 | 进版本库 |
|---|---|---|
| `experiments/` | 实验定义（脚本与说明） | 是 |
| `runs/` | 原始产物（manifest、results.jsonl、checkpoint） | 否 |
| `artifacts/` | 小型关键产物（纪录、汇总统计） | 是 |
| `docs/EXPERIMENTS.md` | 人类可读的结论 | 是 |

```bash
# --run-dir 会自动建目录并写 manifest.json（Python 版本、平台、git 提交、参数）
md5fp enumerate --k 10 --run-dir runs/E-0006-$(date -u +%Y%m%dT%H%M%SZ)
```

详见 [experiments/README.md](experiments/README.md)。

## 边缘设备遍历

`md5fp walk` 提供单核、有序、可断点续跑的遍历接口：状态与结果分别写入
`status.json` 与 `results.jsonl`，可用 `--start/--end` 把空间切分给多台设备。
实现是**单文件、仅标准库**，可直接拷到设备上运行。详见 **[docs/WALK.md](docs/WALK.md)**。

```bash
md5fp walk --start 0 --end 100000000 --target-k 8 \
           --status status.json --results results.jsonl
```

## 社区协作遍历（campaign）

`campaign/` 提供跨设备/社区的持续遍历账本：把 $H$ 按 $2^{40}$ 切成 $2^{88}$ 个分片，
节点领取分片、运行 `walk.py`、按 2 小时心跳续租（租约 6 小时），完成后标记 done；
租约过期后其他节点可从 `next_index` 接管而不重复已完成部分。账本不预分配全空间，
允许 `lowest` / `random` / 指定分片等非顺序选择；状态与结果放在独立
`campaign-state` 分支，采用 PR + GitHub Action 自动校验（方案 B，校验只读、不自动合并）。

```bash
python campaign/tool.py status --state-dir ../md5fp-state/campaign
python campaign/tool.py run --state-dir ../md5fp-state/campaign \
    --owner my-node --backend opencl --target-k 10
python campaign/tool.py validate --state-dir ../md5fp-state/campaign
```

结果按类型独立存放在 `campaign/results/<type>/<input>.json`（`prefix_match`、
`fixed_point`、`digest_equals_reverse` 等，可扩展），全部可离线重算 MD5 校验。
契约、防伪造、PR 流程与历史压缩见 **[campaign/README.md](campaign/README.md)** 和
**[campaign/CONTRACTS.md](campaign/CONTRACTS.md)**。

## 多后端框架

搜索与观测逻辑通过统一的 `Backend` 接口解耦：当前实现包括纯 Python（hashlib）、
C/C++/Rust 标量后端、x86 AVX2 / AVX-512 索引评分，以及开发机 AMD Radeon
780M 的 OpenCL（Rusticl）与 Vulkan（RADV）后端。后续按同一接口接入
ARM NEON/SVE、RISC-V RVV 与 NVIDIA CUDA、AMD HIP/ROCm、Intel oneAPI。
`md5fp bench` 提供 P-0005 的正确性对拍与吞吐基准。详见
**[docs/BACKENDS.md](docs/BACKENDS.md)**。

```bash
python native/build.py                          # 可选：构建 C/C++/Rust/Vulkan 原生后端
# Vulkan 构建依赖：sudo apt install -y libvulkan-dev glslang-tools spirv-tools
md5fp backends                                  # 查看可用后端与能力
md5fp bench --backend all --trials 1000000      # 正确性 + 吞吐基准
md5fp bench --backend opencl --index-trials 500000000   # GPU 热路径（OpenCL）
md5fp bench --backend vulkan --index-trials 500000000   # GPU 热路径（Vulkan）
md5fp pool --start 0 --end 100000000 --target-k 8 \
           --worker opencl:90 --worker native_rust:1 --stop-on-hit \
           --run-dir runs/pool-demo                        # 进程级多后端分片
```

原生后端通过共享库 + ctypes 接入，包含标量、8 路 multi-buffer、x86 AVX2 与
AVX-512 实现，运行时按 CPU 特性选择。搜索层支持批量并把 splitmix/counter 的
"生成→摘要→比较"下沉到原生（`index_scores`），批内 bookkeeping 也整批完成：
CPU 裸评分可达 **13.58 M/s**（Rust AVX-512），完整 `enumerate`/`walk` 约
**13 M/s**，相对 `python` 后端约 **14×**。

OpenCL 后端用 ctypes 加载系统 `libOpenCL`，内核完成候选生成、MD5 与前缀比较，
并用 `index_scores_compact` 在 GPU 端归约批内最大值。Radeon 780M 上完整
`walk` 约 **4.0 G/s**、`enumerate` 约 **3.3–3.9 G/s**，相对 8 核 CPU
聚合约 40×；16 批预取后 GPU busy 约 90–96%，`sclk` 2.7 GHz。

Vulkan 后端由 GLSL 内核（glslangValidator + spirv-opt）和 C shim 组成，
通过 ctypes 暴露同样的 `index_scores_compact` 接口。同一台 Radeon 780M 上
完整 `walk` 约 **2.3–2.5 G/s**、`enumerate` 约 **2.25–2.47 G/s**，当前约为
OpenCL 的 65–70%。

同一台 APU 上 CPU+GPU 并行是负面结果：GPU-only 约 3.82 G/s，加入 1/2/4/7 个
CPU worker 后总吞吐为 3.80/3.19/2.72/3.25 G/s；CPU 会与 GPU 争功耗和频率。
详见 `docs/BACKENDS.md §7.4`。

未完成的设计与后续工作记录在 **[docs/TODO.md](docs/TODO.md)**。

## 目录

```
docs/            理论、既有工作、实验日志、路线图、MD5 介绍、遍历接口、多后端设计、TODO
experiments/     可复现实验的定义
artifacts/       小型关键产物（进版本库）
runs/            原始运行产物（不进版本库）
src/md5fp/       核心库（core / backends / search / checkpoint / results / manifest / walk / bench / cli）
campaign/        社区协作遍历账本：协议、客户端、契约（真实状态在 campaign-state 分支）
tests/           单元测试（零依赖，unittest 即可运行）
```

## 现实预期

初版是纯 Python，吞吐约 2–5 MH/s/核。它用来：

- 把搜索 → 落盘 → 断点续跑 → 复现这条链路走通；
- 在小规模上验证正确性（例如 $k\le 10$）；
- 积累可分析的实验数据。


## 许可

[Apache-2.0](LICENSE)
