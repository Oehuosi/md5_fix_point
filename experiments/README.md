# experiments/ —— 可复现实验的定义

`docs/EXPERIMENTS.md` 记录**结论**；`experiments/` 记录**如何跑出这些结论**。
每个实验一个目录，目录名用 `docs/EXPERIMENTS.md` 里的编号。

```
experiments/
├── README.md
├── TEMPLATE/                          # 复制这个目录开始新实验
├── E-0001-orbit-no-speedup/           # 已完成：周期轨不加速
├── E-0002-birthday-not-applicable/    # 已完成：生日攻击不适用
├── E-0003-no-local-structure/         # 外部实验 + 本地复现待做
├── E-0004-grover-not-practical/       # 已完成：Grover 不实用
├── E-0005-record-growth-x16/          # 已完成：纪录推进 ×16
├── P-0001-truncated-map/              # 计划：截断映射全图统计
├── P-0002-real-orbit-sampling/        # 计划：真实轨道抽样
├── P-0003-prefix-score-distribution/  # 计划：前缀分数分布
├── P-0004-reproduce-k10-k11/          # 标定完成，搜索待部署机
└── P-0005-backend-throughput/         # 计划：多后端基准
```

## 一个实验目录应包含什么

- `README.md`：类型、状态、目的、假设、方法、参数、控制变量、
  预期产物、验收标准、风险与依赖、复现命令。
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
# 编辑 README.md，并在 docs/EXPERIMENTS.md 的总览表登记
```

运行（示例）：

```bash
RUN=runs/P-0004-$(date -u +%Y%m%dT%H%M%SZ)
md5fp enumerate --k 10 --mode counter --run-dir "$RUN"
```

完成后：

1. 把结论写进 `docs/EXPERIMENTS.md`；
2. 值得保留的小产物整理进 `artifacts/`；
3. `runs/` 里的原始数据可随时删除——结论已经落盘。
