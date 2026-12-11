# P-0004 复现 k=10 与 k=11

## 目的

验证初版纯 Python 链路的正确性与真实吞吐；用实测数字替换
`docs/THEORY.md §5` 里的吞吐假设。

## 假设

期望次数为 $16^k$：$k=10$ 约 $2^{40}\approx1.1\times10^{12}$，
$k=11$ 约 $2^{44}\approx1.76\times10^{13}$。
以纯 Python 约 2–5 MH/s/核计，$k=10$ 需数小时到数天，$k=11$ 需数天到数十天。

## 方法

```bash
# k=10（先小预算试跑，确认 manifest/checkpoint 正常，再放开）
RUN=runs/P-0004-k10-$(date -u +%Y%m%dT%H%M%SZ)
md5fp enumerate --k 10 --run-dir "$RUN"

# k=11（在部署机上跑，可反复 --resume）
RUN=runs/P-0004-k11-$(date -u +%Y%m%dT%H%M%SZ)
md5fp enumerate --k 11 --run-dir "$RUN"
```

中断后：

```bash
md5fp enumerate --k 11 --resume --run-dir "$RUN"
```

## 预期产物

- `runs/<run-id>/manifest.json` —— 含实际平台与 Python 版本
- `runs/<run-id>/results.jsonl` —— `prefix_hit` 与 `enumerate_summary`
- 由 `trials / elapsed_seconds` 推出实测吞吐（次/秒）

## 结论

待运行；完成后把实测吞吐与命中串写回本文件，并更新 `docs/THEORY.md §5` 与
`artifacts/records.json`（如果刷新了本地最好成绩）。
