# P-XXXX 实验标题

> 复制本目录并重命名为 `P-XXXX-短名`，然后逐项填写。

## 目的

要回答什么问题？一句话。

## 假设

预期结果及其依据（引用 `docs/THEORY.md` 的哪一节）。

## 方法

```bash
RUN=runs/P-XXXX-$(date -u +%Y%m%dT%H%M%SZ)
md5fp <子命令> <参数> --run-dir "$RUN"
```

参数说明：

- `k=`
- `seed=`
- `mode=`
- `max-trials=`

## 预期产物

- `runs/<run-id>/manifest.json`
- `runs/<run-id>/results.jsonl`
- 汇总统计（如有）：`artifacts/<名称>.json`

## 结果

（运行后填写；或直接链接到 `docs/EXPERIMENTS.md` 的对应条目）

## 结论

（一句话；负面结果同样要写）
