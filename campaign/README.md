# Campaign：社区协作遍历账本

`campaign/` 是面向多设备、多节点持续遍历 $H=\{0\text{–}9,a\text{–}f\}^{32}$ 的协作账本与
本地客户端。它记录哪些分片已被领取、正在进行或已完成，让新节点只做未完成的工作，
并把遍历中发现的有趣结果（自匹配、不动点、摘要等于逆序等）记录到独立路径。

> 定位：**形式上的全局目标 + 社区参与账本**，不承诺现实算力内找到 MD5 不动点。
> 完整遍历 $2^{128}$ 在 4 G/s 下仍需约 $2.68\times10^{21}$ 年；分片大小与租约参数是
> 为了协作与可续跑，而不是为了“算完”。

契约细节（状态 schema、租约、PR 校验、防伪造、扩展结果类型、历史压缩）见
[`CONTRACTS.md`](CONTRACTS.md)。

## 为什么分片大小为 $2^{40}$

一个分片包含 $2^{40}=1{,}099{,}511{,}627{,}776$ 次候选，共

$$2^{128-40}=2^{88}=309{,}485{,}009{,}821{,}345{,}068{,}724{,}781{,}056$$

个分片（约 $3.095\times10^{26}$）。不同单体设备跑完一个分片的量级：

| 设备/后端（实测吞吐） | 单分片耗时 | 说明 |
|---|---:|---|
| OpenCL 核显 ~4.03 G/s | ~273 s（4.5 min） | 适合短任务与快速审计 |
| Vulkan 核显 ~2.57 G/s | ~428 s（7.1 min） | 同上 |
| 8 核 native ~91 M/s | ~3.36 h | 台式/服务器 CPU |
| 单核 native ~13.07 M/s | ~23.4 h | 边缘/单核持续跑 |
| Python ~1.9 M/s | ~6.7 天 | 慢速节点，需要多次心跳 |

分片太大（如 $2^{50}$）会让弱设备长时间占租约并增加重复劳动；太小（如 $2^{32}$）会让
状态文件数量爆炸、PR/心跳开销过高。$2^{40}$ 在 GPU 上是一次几分钟的原子任务，在单核
上也能以周为单位完成，状态文件只按“被触碰过的分片”稀疏生成，不需要预分配全空间。

默认租约与心跳：

- 心跳间隔：2 小时；
- 租约时长：6 小时（3 个心跳间隔）；
- 租约过期后可被其他节点接管，并从 `next_index` 继续，不重复已完成部分；
- 允许非顺序选片：`lowest`（最低可用）、`random`（随机探测）、显式 `--shard`。

## 目录

```text
campaign/
├── README.md        # 本文件：使用说明与设计概览
├── CONTRACTS.md     # 状态/结果/PR/防伪造/历史压缩契约
├── protocol.py      # 状态机、结果校验器、提案校验（仅标准库）
├── tool.py          # CLI：status/claim/heartbeat/release/finish/run/validate
├── state/
│   └── README.md    # 状态目录占位说明（真实账本在 campaign-state 分支）
└── results/
    └── README.md    # 结果目录占位说明
```

仓库根目录下的 `src/` 仍是搜索实现；`walk.py` 保持单文件零依赖，可作为 campaign 的
工作进程。`campaign/` 只依赖标准库，不导入 `md5fp` 包。

## 快速开始（本地模拟）

```bash
# 查看空账本状态
python campaign/tool.py status --state-dir /tmp/md5fp-campaign

# 领取一个分片（默认 40 位分片）
python campaign/tool.py claim --state-dir /tmp/md5fp-campaign --owner node-a

# 运行：领取/续跑、调用 walk、定时心跳、完成或释放
# 生产环境建议用小分片测试或指定 --target-k 10；GPU 上单分片约数分钟
python campaign/tool.py run \
  --state-dir /tmp/md5fp-campaign \
  --owner node-a \
  --target-k 10 \
  --backend opencl

# 校验全部状态与结果
python campaign/tool.py validate --state-dir /tmp/md5fp-campaign
```

测试或实验可以用 `--shard-bits 8` 等小分片快速跑通；正式账本固定使用默认值 40。

## 使用 `campaign-state` 分支（方案 B：PR + 校验 bot）

`campaign-state` 是专用状态分支，可保留代码快照（允许落后于 `main`，不影响账本）；
账本数据始终在独立的 `campaign/state/` 与 `campaign/results/` 目录，和代码路径不冲突，
可以随时合并回主分支。针对 `campaign-state` 的 PR 只允许修改这两个数据目录。

推荐用独立 worktree 操作状态：

```bash
# 一次性：拉取已初始化的状态分支到相邻目录
git fetch origin campaign-state
git worktree add ../md5fp-state campaign-state

# 每个节点从最新状态开始
cd ../md5fp-state
git pull --rebase origin campaign-state
git switch -c campaign/node-a-$(date +%Y%m%d%H%M%S)
```

在代码仓库中运行客户端，把 `--state-dir` 指向 worktree 中的 `campaign/`：

```bash
python campaign/tool.py run \
  --state-dir ../md5fp-state/campaign \
  --owner node-a \
  --backend opencl \
  --target-k 10 \
  --hook 'cd ../md5fp-state && git add campaign/state campaign/results && git commit -m "campaign($CAMPAIGN_ACTION): $CAMPAIGN_SHARD" && git push'
```

`--hook` 会在 `run` 的 heartbeat/finish/release 时机触发（首次 claim 的状态随第一次
同步一并提交），环境变量：

- `CAMPAIGN_ACTION`：`heartbeat` / `finish` / `release`
- `CAMPAIGN_SHARD`：分片 hex
- `CAMPAIGN_OWNER`：节点标识
- `CAMPAIGN_STATE_DIR`：状态目录

节点把分支推到 fork/远端并开 PR 到 `campaign-state`。GitHub Action
`.github/workflows/campaign-validate.yml` 会自动运行：

```bash
# 可信 base 校验器 + head 数据；校验整仓库路径范围、状态转移、租约冲突与结果
python3 base/campaign/tool.py validate --base-root base --head-root head
```

Action 只使用只读权限校验，不执行 head 中的代码，也不自动合并；校验通过后由维护者合并
（后续可升级为 bot 自动合并低风险状态更新）。仓库已配置分支保护：`main` 与
`campaign-state` 要求 PR 合入且禁止 force push/删除，`campaign-state` 的必需检查为
`validate`。本地也可以对两个 campaign 数据目录运行
`python campaign/tool.py validate --base-dir ... --head-dir ...`。若合并冲突或租约已被
其他节点接管，应停止当前分片并重新拉取最新状态。

若主分支更新了 `campaign/` 校验器或 workflow，需要同步到 `campaign-state`：从同一仓库的
`main` 分支向 `campaign-state` 发 PR；Action 对该来源自动使用 `--allow-code-sync`
放行代码路径（普通 PR 仍只允许改数据目录），合并后状态分支就拥有最新校验器。

> 说明：`--hook` 只是把状态同步交给用户的脚本/git 流程；心跳 PR 合并延迟超过租约时，
> 其他节点可能按规则接管。生产部署应保证心跳提交能及时合并，或把 `--lease-seconds`
> 调大以适配合并延迟。

## 结果类型

结果文件独立存放在 `campaign/results/<type>/<input>.json`，每个 `(type, input)` 只保留
第一份且不可修改；所有结果都能离线重算 MD5 校验。

| 类型 | 含义 | 校验 |
|---|---|---|
| `prefix_match` | 与自身 MD5 的公共前缀 >= `target_k` | `digest==MD5(input)`，`score==common_prefix`，`score>=target_k` |
| `fixed_point` | 32 位自匹配（不动点） | `digest==MD5(input)` 且 `digest==input` |
| `digest_equals_reverse` | MD5 摘要等于输入逆序 | `digest==MD5(input)` 且 `digest==input[::-1]` |

扩展新类型见 [`CONTRACTS.md`](CONTRACTS.md) §6/§8：在 `protocol.py` 注册 verifier 并补
文档和测试。

> 重要限制：当前所有搜索后端只计算前缀分数，因此遍历过程中能自动发现的是
> `prefix_match` / `fixed_point`。`digest_equals_reverse` 等非前缀性质需要内核/后端增加
> 谓词，或对候选集合单独扫描；不能假设现有 GPU/CPU 内核会自动发现所有有趣结果。

`run` 默认把 walk 的命中（`score >= target_k`）转换为 `prefix_match` 文件；若
`score == 32` 会额外写入 `fixed_point`。结果来自本分片区间（`walk` 的 status 记录可
追溯），并由 `write_result` 再次自校验后落盘。

## 防伪造与审计（摘要）

- **结果**：重算 MD5 即可验证；未知类型拒绝；路径与内容绑定；不可修改/删除。伪造一个
  真结果等价于真实找到该性质。
- **状态**：PR 身份（GitHub 账号/签名提交）+ schema/转移校验；`best` 也重算校验；
  `done` 无法密码学证明“算完”，通过随机 GPU 重算审计（单分片约 4.5 分钟）、高分数复核、
  速率与信誉管理缓解。
- **比特币类比**：借鉴“只追加账本、首个合法领取、自校验结果”，但不需要 PoW；早期
  社区规模用身份 + 校验 + 随机审计即可，未来可加节点签名或独立协调服务。

详见 [`CONTRACTS.md`](CONTRACTS.md) §9。

## 历史压缩

`campaign-state` 的每个被触碰分片约几百字节，稀疏状态下增长缓慢；规模变大后按
[`CONTRACTS.md`](CONTRACTS.md) §10 做定期快照压缩：在无开放 PR 窗口用当前文件树生成
单个快照提交，旧历史打 tag 保留，结果目录永久保留。协议只依赖当前文件树，不依赖
Git 历史细节。

## 与主仓库的关系

- `src/md5fp/walk.py` 负责单分片内的确定性遍历、检查点与结果 JSONL；
- `campaign/` 负责分片级协调、租约、结果归档与 PR 校验；
- 主仓库的 `docs/TODO.md` 记录 campaign 的后续增强（GitHub Action、节点签名、在线
  协调服务、非前缀谓词内核支持、历史压缩自动化等）。
