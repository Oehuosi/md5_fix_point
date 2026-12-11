# experiments/ —— 可复现实验的定义

`docs/EXPERIMENTS.md` 记录**结论**；`experiments/` 记录**如何跑出这些结论**。
每个实验一个目录，目录名用 `docs/EXPERIMENTS.md` 里的编号：

```
experiments/
├── README.md
├── TEMPLATE/              # 复制这个目录开始新实验
│   └── README.md
└── P-0001-truncated-map/  # 示例：截断映射全图统计
    └── README.md
```

## 一个实验目录应包含什么

- `README.md`：目的、假设、完整命令、预期产物、已知结论。
- 可执行脚本（可选）：`run.sh` 或 `*.py`。若只是一条命令，直接写在 README 里。
- **不要**在这里放运行产物；产物统一写到 `runs/<run-id>/`。

## 三级产物模型

```
experiments/<实验编号>/      # 定义（进版本库）
        │  运行
        ▼
runs/<run-id>/               # 原始产物（不进版本库，机器本地）
        │  人工筛选
        ▼
artifacts/                   # 小型关键产物（进版本库）
        │  写结论
        ▼
docs/EXPERIMENTS.md          # 人类可读日志（进版本库）
```

`runs/<run-id>/` 由 `md5fp ... --run-dir runs/<run-id>` 自动生成，包含：

- `manifest.json` —— Python 版本、平台、git 提交、参数、时间
- `results.jsonl` —— 结构化结果
- `checkpoint.json` —— 断点续跑游标

## 新建一个实验

```bash
cp -r experiments/TEMPLATE experiments/P-XXXX-你的实验名
# 然后编辑 experiments/P-XXXX-你的实验名/README.md
```

运行（示例）：

```bash
RUN=runs/P-0001-$(date -u +%Y%m%dT%H%M%SZ)
md5fp enumerate --k 10 --run-dir "$RUN"
```

完成后：

1. 从 `runs/<run-id>/` 里提炼结论，写进 `docs/EXPERIMENTS.md`；
2. 如果有值得保留的小产物，整理成精简格式放进 `artifacts/`；
3. `runs/` 里的原始数据可以随时删除——结论已经落盘。
