# P-0001 截断映射的全图统计

## 目的

在完整可枚举的截断映射上，检验"MD5 近似随机函数"这一假设（`docs/THEORY.md §2`）。

## 假设

若假设 A 成立，则对
$f_d(x)=\text{first } d \text{ hex of } \mathrm{MD5}(\mathrm{ascii}(x))$，
在 $16^d$ 个节点上应有：

- 不动点个数 $\sim\mathrm{Poisson}(1)$；
- 从随机点出发的轨道长度 $\sim\sqrt{\pi N_d/2}$，其中 $N_d=16^d$；
- 环长分布近似 $P(L=k)\approx 1/k$（$k\ll\sqrt{N_d}$）。

## 方法

对 $d=5,6,7$ 分别：

1. 遍历 $x\in\{0\text{–}9,a\text{–}f\}^d$，算 $f_d(x)$ 并转回索引；
2. 构建后继数组 `succ[uint32]`；
3. 统计不动点、环长、尾长、连通分量。

可行性：$d=7$ 时 $16^7=2^{28}$，`uint32` 后继数组约 1 GB。

> TODO：census 脚本尚未实现（Phase 1 工作）。当前先记录实验定义。

## 运行

（脚本完成后补充，预计形式）

```bash
RUN=runs/P-0001-$(date -u +%Y%m%dT%H%M%SZ)
python experiments/P-0001-truncated-map/census.py --d 7 --run-dir "$RUN"
```

## 预期产物

- `runs/<run-id>/manifest.json`
- `runs/<run-id>/results.jsonl`（每个 $d$ 一条汇总记录）
- `artifacts/stats-P-0001.json`（精简汇总）

## 结论

待运行。
