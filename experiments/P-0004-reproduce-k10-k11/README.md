# P-0004 复现 $k=10$ / $k=11$ 并标定吞吐

- **类型**：实验（标定已完成，完整搜索待部署机）
- **状态**：**吞吐标定已完成**；$k=10$/$k=11$ 完整搜索未运行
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

### 阶段二：完整搜索（待做）

在部署机上：

```bash
RUN=runs/P-0004-k10-$(date -u +%Y%m%dT%H%M%SZ)
md5fp enumerate --k 10 --mode counter --run-dir "$RUN"

RUN=runs/P-0004-k11-$(date -u +%Y%m%dT%H%M%SZ)
md5fp enumerate --k 11 --mode counter --run-dir "$RUN"
```

中断后 `--resume --run-dir "$RUN"`。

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

- 开发机跑 $k=10$ 需约 20 小时（8 核聚合），$k=11$ 约 13 天；
  完整搜索应在部署机或实现多进程调度后进行；
- `splitmix` 比 `counter` 慢约 2.3 倍，**大搜索建议用 `counter`**。

## 复现

```bash
# 标定（约 2 秒）
md5fp enumerate --k 32 --max-trials 3000000 --mode counter

# 完整搜索（部署机）
RUN=runs/P-0004-k10-$(date -u +%Y%m%dT%H%M%SZ)
md5fp enumerate --k 10 --mode counter --run-dir "$RUN"
```
