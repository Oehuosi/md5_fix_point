# P-0004 复现 $k=10$ / $k=11$ 并标定吞吐

- **类型**：实验（标定完成，完整搜索待执行）
- **状态**：**吞吐标定已完成**；原生后端接入后已可在开发机执行，完整搜索未运行
- **对应日志**：`docs/EXPERIMENTS.md` P-0004

## 目的

1. 用实测数字替换 `docs/THEORY.md §5` 里的吞吐假设；
2. 验证"搜索 → 落盘 → 断点续跑 → 复现"链路；
3. 在部署机上复现 $k=10$、$k=11$。

## 假设

- 期望次数 $16^k$：$k=10$ 约 $2^{40}$，$k=11$ 约 $2^{44}$；
- 纯 Python 单核吞吐在 $10^6$ 量级（而非最初假设的 $5\times10^6$）。

## 方法

### 阶段一：吞吐标定（已完成）

固定 `--k 32 --max-trials N`（永不命中，纯计时），分别测：

- `counter` / `splitmix` 两种候选模式；
- 单核与 16 进程（8 物理核）聚合；
- 用微基准拆分各项开销。

### 阶段二：完整搜索（k=10 / k=11 已完成）

原生 `native_rust` AVX-512 单核实测约 13 M/s；8 worker pool 实测聚合约
**91 M/s**；OpenCL/Rusticl（Radeon 780M）完整搜索约 **4.0 G/s**。
期望次数为 $16^k$，中位数约为期望的 0.69 倍：

| 目标 | 期望次数 | 单核期望 | 8 worker 期望 | GPU 期望 | GPU 中位数 |
|---|---:|---:|---:|---:|---:|
| $k=10$ | $2^{40}$ | 23.4 小时 | 3.4 小时 | 4.6 分钟 | 3.2 分钟 |
| $k=11$ | $2^{44}$ | 15.6 天 | 2.2 天 | 1.2 小时 | 51 分钟 |
| $k=12$ | $2^{48}$ | 249 天 | 35.8 天 | 19.5 小时 | 13.5 小时 |
| $k=13$ | $2^{52}$ | 10.9 年 | 1.43 年 | 13 天 | 9 天 |

k=10 与 k=11 均已完成（OpenCL，counter；k=11 用 `walk`）。Vulkan 当前约 2.6 G/s，
可作为对比/兜底：

```bash
RUN=runs/P-0004-k10-$(date -u +%Y%m%dT%H%M%SZ)
md5fp enumerate --k 10 --mode counter --backend opencl \
  --max-trials 4398046511104 --run-dir "$RUN"

# 中断后
md5fp enumerate --k 10 --mode counter --backend opencl --resume --run-dir "$RUN"
```

`enumerate` 在首次命中时停止。若想在固定区间上做可复现的完整统计，可加
`--max-trials`；或用 `pool --stop-on-hit` 组合 GPU 与 CPU worker：

```bash
md5fp pool --start 0 --end 1099511627776 --target-k 10 --stop-on-hit \
  --worker opencl:90 --worker native_rust:1 --run-dir runs/P-0004-k10-pool
```


### k=10 结果（2026-12-13，已完成）

```bash
md5fp enumerate --k 10 --mode counter --backend opencl \
  --max-trials 4398046511104 \
  --run-dir runs/P-0004-k10-20261213T153857Z
```

| 项 | 值 |
|---|---:|
| 状态 | `hit` |
| trials | 1,137,721,645,522 |
| 命中 index | 1,137,721,645,521 |
| 命中 input | `000000000000000000000108e57e99d1` |
| digest | `0000000000321342ab078e41560c2268` |
| score | 10 |
| 耗时 | 288.75 s（4 分 49 秒） |
| 实际吞吐 | 3.94 G/s |
| trials / 期望 | 1.0348 |
| `md5fp score` 复核 | score=10 |

实际 trials 约为期望 $2^{40}$ 的 **1.03×**；比上限 $2^{42}$ 早很多命中。
manifest 记录的提交为 `23f8f9a`，`runs/` 目录不提交，结果已整理进
`artifacts/P-0004-results.json`。



### k=11 结果（2026-12-13/14，已完成）

```bash
md5fp walk --start 0 --end 70368744177664 --target-k 11 --stop-on-hit \
  --backend opencl --quiet \
  --status runs/P-0004-k11-20261213T155914Z/status.json \
  --results runs/P-0004-k11-20261213T155914Z/results.jsonl
```

| 项 | 值 |
|---|---:|
| 状态 | `hit` |
| trials | 1,629,811,866,365 |
| 命中 index | 1,629,811,866,364 |
| 命中 input | `00000000000000000000017b785b7afc` |
| digest | `00000000000f7343578becce8255307c` |
| score | 11 |
| 耗时 | 395.10 s（6 分 35 秒） |
| 实际吞吐 | 4.125 G/s |
| trials / 期望 | 0.0926 |
| `md5fp score` 复核 | score=11 |

k=11 的命中明显早于期望：只用了 $2^{44}$ 的约 **9.3%**（约 8.8% 的随机样本会在
这么早命中）。这是单次样本，不能据此推断分布；k=10 的比值是 1.035，两者合起来
仍只是很小的样本。结果已整理进 `artifacts/P-0004-results.json`。


## 阶段一实测结果（2026-12-11）

硬件：AMD Ryzen 7 7840H，8 物理核 / 16 线程，60 GiB，Python 3.12.3。

| 指标 | 优化前 | 优化后 |
|---|---:|---:|
| 单核 `counter` | 1.18 M/s | **1.94 M/s** |
| 单核 `splitmix` | 0.64 M/s | **0.86 M/s** |
| 8 核聚合 `counter` | — | **15.3 M/s** |

微基准（单核，2M 次）：

| 项目 | 吞吐 |
|---|---:|
| 裸 `hashlib.md5(32B).hexdigest()` | 4.16 M/s |
| 候选生成：`f-string` | 10.9 M/s |
| 候选生成：`to_bytes().hex()` | 19.3 M/s |
| 前缀比较：逐字符循环 | 1.45 M/s |
| 前缀比较：切片比较 | 16.5 M/s |
| splitmix 整数运算 | 1.36 M/s |

优化手段（`[perf](search)` 提交）：

1. 首字符不同则分数必为 0，跳过逐字符比较；
2. 候选生成改用 `to_bytes(16,"big").hex()`（输出完全一致）；
3. 属性查找与模式判断提到循环外，循环改为 `index < stop`。

结论：单核提升约 64%，聚合吞吐为 **8 物理核 × 1.9 M/s**（SMT 无额外收益）。

## 预期产物

- `runs/<run-id>/manifest.json`
- `runs/<run-id>/results.jsonl`（`prefix_hit` + `enumerate_summary`）
- 实测吞吐 = `run_trials / elapsed_seconds`

## 验收标准

- 链路：命中记录、检查点、续跑一致性全部通过（已有单元测试覆盖）；
- 标定：同一机器重复测量差异 < 10%；
- 完整搜索：$k=10$ 命中并记录输入/摘要/索引。

## 风险与依赖

- 开发机 GPU（OpenCL，16 批预取）跑 $k=10$ 约 4.6 分钟、$k=11$ 约 1.2 小时；
  8 核 CPU 聚合则分别约 3.4 小时、2.2 天；
- `splitmix` 比 `counter` 慢约 2.3 倍，**大搜索建议用 `counter`**。

## 复现

```bash
# 标定（约 2 秒）
md5fp enumerate --k 32 --max-trials 3000000 --mode counter

# 完整搜索（部署机）
RUN=runs/P-0004-k10-$(date -u +%Y%m%dT%H%M%SZ)
md5fp enumerate --k 10 --mode counter --run-dir "$RUN"
```
