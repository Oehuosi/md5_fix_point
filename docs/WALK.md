# 单核有序遍历接口（`md5fp walk`）

面向**边缘设备**的暴力遍历接口：单线程、单进程、低内存，只占一个物理核；
遍历顺序固定；可从任意一点开始；随时中断、随时续跑；进度、状态、结果全部落盘。

实现位于 [`src/md5fp/walk.py`](../src/md5fp/walk.py)。该文件**只依赖 Python 标准库**，
可以单独拷贝到设备上运行，不要求安装 `md5fp`。

---

## 1. 快速开始

```bash
# 包内命令
md5fp walk --start 0 --end 100000000 --target-k 8 \
           --status status.json --results results.jsonl

# 或：只拷贝这一个文件到边缘设备
python3 md5fp_walk.py --start 0 --end 100000000 --target-k 8 \
        --status status.json --results results.jsonl
```

遍历结束后：

- `status.json` —— 状态与进度；
- `results.jsonl` —— 只包含 `score >= target_k` 的命中记录，以及一条结束摘要。

## 2. 遍历顺序

采用 **counter 模式**：索引 $i$ 直接映射为 32 位零填充十六进制串，

$$
i \;\longmapsto\; \text{hex}_{32}(i)
$$

因此遍历是**严格递增**的，等价于字典序：`000…0000`, `000…0001`, …。
没有随机跳转，天然适合把空间切成区间分给多台设备。

## 3. 参数

| 参数 | 说明 |
|---|---|
| `--start` | 起点：32 位 hex 或整数索引 |
| `--end` | 终点（**不含**），用于区间切分；省略时直到 $2^{128}$ |
| `--target-k` | 命中阈值 $k$（1..32，默认 32 即不动点） |
| `--status` | 状态文件路径（默认 `status.json`） |
| `--results` | 结果 JSONL 路径（默认 `results.jsonl`） |
| `--resume` | 从状态文件的 `next_index` 继续 |
| `--stop-on-hit` | 命中后立即停止（默认继续扫完区间） |
| `--max-trials` | 本次运行最多尝试次数（到上限即暂停，可续跑） |
| `--flush-every` | 每多少次尝试写一次状态（默认 0：只按时间） |
| `--flush-seconds` | 每隔多少秒写一次状态（默认 5） |
| `--backend` | `python`（默认，内置零依赖） / `auto` / 已注册后端名（含 `opencl`、`vulkan`） |
| `--backend-module` | 自定义后端：`module:ClassName`（对象需实现 `digest_hex`） |
| `--batch-size` | 批量大小；`0`=自动（原生 4096、OpenCL 16 MiB、Vulkan 8 MiB，否则逐项） |
| `--quiet` | 不打印进度 |

关于 `--start` / `--end` 的解析：

- 恰好 32 个 `[0-9a-f]` 字符的字符串按**十六进制**解析；
- 其他形式按 Python 整数字面量解析，支持 `0x...`、`0b...`、十进制；
- 建议跨越半个空间时显式写 `0x...`，避免 32 位十进制与 hex 的歧义。

## 3.1 后端选择

- **默认**：`--backend python`，使用文件内置的 hashlib 实现，不导入 `md5fp`，
  因此 `walk.py` 可以单独拷贝到设备上运行。
- **已安装 `md5fp`**：`--backend auto`（按优先级选最快可用后端）或
  `--backend <name>`（指定后端）。
- **外部模块**：`--backend-module module:ClassName`，加载任意提供
  `digest_hex(data: bytes) -> str` 的对象。适合在设备上放一个编译好的模块，
  而不安装完整包。

多后端框架的整体设计见 [`BACKENDS.md`](BACKENDS.md)。

## 4. 多设备切分

把 $[0, 2^{128})$ 切成互不重叠的区间，每台设备负责一段：

```bash
# 设备 A：[0x0, 0x4000...0)
md5fp walk --start 0x0 --end 0x40000000000000000000000000000000 \
           --target-k 8 --status a.status.json --results a.jsonl

# 设备 B：[0x4000...0, 0x8000...0)
md5fp walk --start 0x40000000000000000000000000000000 \
           --end   0x80000000000000000000000000000000 \
           --target-k 8 --status b.status.json --results b.jsonl
```

区间是左闭右开，不会重复或遗漏。

如果希望在多台设备/社区之间共享进度、自动领取分片与记录结果，使用顶层
`campaign/` 协作账本：它把空间按 $2^{40}$ 分片，调用本文件实现的 `walk.py` 作为
工作进程，并维护租约/心跳与结果归档。详见 [`campaign/README.md`](../campaign/README.md)
与 [`campaign/CONTRACTS.md`](../campaign/CONTRACTS.md)。`walk.py` 本身仍保持单文件、
仅标准库，不依赖 campaign。

## 5. 状态文件

原子写（临时文件 + `os.replace`），随时可被外部读取而不会读到半个文件。

| 字段 | 含义 |
|---|---|
| `state` | `running` / `paused` / `completed` / `error` |
| `reason` | `end` / `hit` / `max_trials` / `signal` / 错误信息 |
| `pid`, `host` | 进程与主机，便于监控 |
| `target_k` | 命中阈值 |
| `start_index`, `start_hex` | 本次任务的起点 |
| `end_index`, `end_hex` | 区间终点（到 $2^{128}$ 时为 `null`） |
| `next_index`, `next_hex` | 下一个待处理候选（续跑游标） |
| `trials` | 累计尝试次数（跨续跑） |
| `hits` | 累计命中数（跨续跑） |
| `best_score` | 目前见过的最大分数 |
| `best_input`, `best_digest` | 最大分数对应的串与摘要 |
| `started_at`, `updated_at` | ISO 时间 |
| `elapsed_seconds` | 本次进程运行时长 |
| `trials_per_second` | 本次进程吞吐 |

## 6. 结果文件（JSONL）

只记录命中与结束时的一条摘要：

```json
{"kind":"hit","score":8,"input":"...","digest":"...","index":123,"index_hex":"...","schema":1,"timestamp":"..."}
{"kind":"summary","state":"completed","reason":"end","start_index":0,"next_index":100000000,"trials":100000000,"hits":...}
```

命中记录满足 `score >= target_k`；低于阈值的候选不会写入结果文件
（但其最大值仍记录在 `status.json` 的 `best_*` 字段里）。

## 7. 断点续跑

```bash
# 第一次：跑到 --max-trials 上限或收到信号，state 变为 paused
md5fp walk --start 0 --end 1000000000 --target-k 8 \
           --status s.json --results r.jsonl --max-trials 50000000

# 续跑：从 s.json 的 next_index 继续，trials/hits 累加
md5fp walk --resume --end 1000000000 --target-k 8 \
           --status s.json --results r.jsonl
```

`--resume` 优先于 `--start`。若状态文件不存在或不可解析，则要求提供 `--start`。

## 8. 状态机与信号

```
running ──(到达 end)──────────▶ completed (reason=end)
   │
   ├──(score>=k 且 --stop-on-hit)▶ completed (reason=hit)
   ├──(达到 --max-trials)───────▶ paused    (reason=max_trials)
   ├──(SIGINT / SIGTERM)───────▶ paused    (reason=signal)
   └──(异常)────────────────────▶ error
```

收到 `SIGINT`/`SIGTERM` 时不会丢进度：先把状态原子落盘，再正常退出。
退出码：`0` 表示正常结束（completed 或干净暂停），`2` 表示参数错误。

## 9. 性能

在开发机（AMD Ryzen 7 7840H + Radeon 780M，单进程、`counter` 模式）实测：

| 后端 | 吞吐 |
|---|---:|
| 内置 `python` | 1.91 M trials/s |
| `native_rust`（AVX-512） | 13.07 M trials/s |
| `native_c`（AVX-512） | 11.66 M trials/s |
| `opencl`（Rusticl / 780M，16 批预取） | **4030 M trials/s** |
| `vulkan`（RADV / 780M，8 批预取） | 2569 M trials/s |

状态默认每 5 秒按时间落盘（`--flush-every 0 --flush-seconds 5`）；
`--stop-on-hit` 或进程退出时总会写最终状态。单进程不启用多线程或多进程，
因此对边缘设备的 CPU/内存占用是可控且可预测的。`--batch-size 0` 会自动使用
后端的 `preferred_batch_size`（原生 4096、OpenCL 16 MiB、Vulkan 8 MiB）；批内 bookkeeping
整批完成，GPU 还可在设备端归约批内最大值，避免回传整批分数。

## 10. 与 `enumerate` 的分工

| | `md5fp enumerate` | `md5fp walk` |
|---|---|---|
| 目标 | 搜索并尽快命中（命中即停） | 遍历指定区间，记录所有命中 |
| 进度 | 检查点 + 结果 | 完整状态文件（含吞吐、主机、PID） |
| 起点 | `--start` 索引 | 32-hex 或索引 |
| 区间 | `--max-trials` | `--end` 左闭右开 |
| 部署 | 需要安装包 | 单文件、仅标准库 |
