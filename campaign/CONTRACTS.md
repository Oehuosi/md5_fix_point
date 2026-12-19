# Campaign 契约（CONTRACTS）

本文件定义 `campaign/` 的状态机、文件布局、Git 工作流、结果类型与防伪造规则。
实现以 `campaign/protocol.py` 为准，校验入口为 `campaign/tool.py validate`。

## 1. 全局目标与定义域

目标是社区共同遍历全部 32 位小写十六进制串：

- 定义域 $H=\{0\text{–}9,a\text{–}f\}^{32}$，$|H|=2^{128}$；
- 对索引 $i\in[0,2^{128})$，候选串为 16 字节大端整数的 32 位 hex 文本；
- $f(x)=\mathrm{hexdigest}(\mathrm{MD5}(\mathrm{ascii}(x)))$；
- 按 `counter` 模式顺序遍历覆盖全部候选（`splitmix` 为置换，也覆盖全域，但本 campaign
  的“已遍历区间”以 `counter` 索引为准）。

这是一个**形式上的全局目标 + 社区参与账本**，不承诺在现实算力内找到不动点。
账本不预分配全空间：只有被节点触碰过的分片才会产生状态文件。

## 2. 分片几何

| 项 | 默认值 |
|---|---|
| `shard_bits` | 40 |
| 分片大小 | $2^{40}=1{,}099{,}511{,}627{,}776$ 次候选 |
| 分片数 | $2^{88}=309{,}485{,}009{,}821{,}345{,}068{,}724{,}781{,}056$ |
| shard id | 88 位整数，编码为 22 位小写 hex |
| 分片范围 | `[sid << 40, (sid + 1) << 40)` |

状态中 `start` / `next_index` 使用 32 位小写 hex；`end` 通常为 32 位 hex，最后一个分片的
右端点 $2^{128}$ 用 33 位字符串 `"100000000000000000000000000000000"` 表示。

允许任意分片选择顺序：

- `lowest`：从 shard 0 开始找第一个缺失 / `released` / 租约过期的分片；
- `random`：在全部 $2^{88}$ 个分片中随机探测；
- 显式指定：`--shard <hex 或整数>`。

`shard_bits` 可由工具参数改变（测试用小值），但社区正式账本固定为 40。

## 3. 状态分支与目录布局

专用分支：`campaign-state`。该分支是代码仓库的独立分支，可保留代码快照（允许落后于
`main`，不影响账本）；状态与结果始终放在独立的 `campaign/state/` 与 `campaign/results/`
目录，与代码路径不冲突，可随时合并回 `main`。为保持审计简单，针对该分支的 PR
**只允许**修改下面两个数据目录，由 §7.1 的 GitHub Action 强制检查。数据根目录约定为该
分支下的 `campaign/`：

```text
campaign/
├── state/
│   └── shards/
│       └── <shard hex 前 2 位>/<shard hex 剩余位>.json
└── results/
    └── <result type>/<input 32 位 hex>.json
```

- 默认 40 位分片：`campaign/state/shards/ab/cdef...json`，文件名共 22 位 hex。
- 每个分片一个独立 JSON 文件，避免单文件热点与合并冲突。
- `campaign/state/.locks/` 仅用于本地进程互斥，**不要提交**。
- 主分支可以保留 `campaign/state/README.md`、`campaign/results/README.md` 作为占位说明；
  真实账本以 `campaign-state` 分支为准。

## 4. 状态记录 schema

状态文件顶层字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `schema` | int | 必须为 `1` |
| `kind` | str | 必须为 `"campaign_shard"` |
| `shard` | str | 22 位（默认）小写 hex 分片 id |
| `shard_bits` | int | 分片位宽，默认 40 |
| `start` | str | 32 位 hex，等于 `shard << shard_bits` |
| `end` | str | 32 位 hex 或 `"1"+"0"*32` |
| `next_index` | str | 下一个待算索引，`start <= next_index <= end` |
| `status` | str | `claimed` / `done` / `released` |
| `owner` | str | 节点标识，非空、<=128 字符、无控制字符 |
| `updated_at` | str | UTC ISO 8601 时间 |
| `lease_until` | str/null | `claimed` 必填；`done`/`released` 可省略 |
| `backend` | str? | 最近使用的后端名称（可选） |
| `best` | object? | 当前分片内最佳前缀分数（可选） |

`best` 结构：

```json
{
  "score": 13,
  "input": "4b43057c630442cee0f28d8cb828f2ac",
  "digest": "4b43057c630443e287ab2bbb72af534a"
}
```

校验规则：

- `best.input` 和 `best.digest` 必须为 32 位小写 hex；
- `best.digest == MD5(best.input)`；
- `best.score == common_prefix(best.input, best.digest)`；
- `best` 只允许单调不降；同分时不得替换原有 input/digest。
- `score == 0` 时允许 `input`/`digest` 为 `null`（表示尚无有效最佳）。

### 状态转移

```text
(不存在) --claim--> claimed
claimed --heartbeat(同 owner, 租约未过期)--> claimed
claimed --finish(owner)--> done           (next_index = end)
claimed --release(owner)--> released      (保留 next_index 与 best)
claimed(租约过期) --claim(新 owner)--> claimed  (保留 next_index 与 best)
released --claim(任意 owner)--> claimed   (保留 next_index 与 best)
done: 终态，不可修改
```

非法转移：

- 租约未过期的 `claimed` 被其他 owner 修改或接管；
- `done` 被修改或删除；
- `next_index` 回退；
- `best` 回退或同分替换；
- 删除状态文件。

## 5. 心跳与租约

| 参数 | 默认值 | 说明 |
|---|---|---|
| 心跳间隔 | 2 小时（7200 s） | 节点更新 `next_index`/`best` 并续租 |
| 租约时长 | 6 小时（21600 s） | 自最近一次 claim/heartbeat 起算 |
| 关系 | 租约 = 3 × 心跳 | 允许连续错过 2 次心跳仍保住租约 |

规则：

1. 领取时写入 `lease_until = now + 6h`。
2. 心跳把 `lease_until` 续到 `now + 6h`，并更新 `next_index`、`best`、`updated_at`。
3. 当前时间 `>= lease_until` 视为租约过期；其他节点可以接管，接管必须保留
   `next_index` 与 `best`，从该进度继续。
4. 原节点一旦发现 `LeaseLost`（心跳失败、owner 变化、租约过期）必须立即停止本地
   walk 子进程，且不得再写该分片状态；本地已发现的、可自校验的结果仍可单独提交。
5. 节点主动停止（SIGINT/SIGTERM）时应 `release` 并保留进度；异常退出则等待租约过期后
   由其他节点接管。
6. 若 PR 合并延迟：bot 以**合并/校验时刻**判断 base 记录的租约是否过期。租约未过期时
   不同 owner 的接管 PR 会被拒绝，节点应等待过期后重试。

补充：PR 方案下心跳本身也要经过 commit + PR 合并，2 小时间隔给 GitHub 操作和人工
合并留出余量；单分片在 Python 后端下需约 6.7 天、GPU 下仅数分钟，心跳次数差异很大。

## 6. 结果记录 schema 与类型

每个 `(type, input)` 对应一个不可变文件：
`campaign/results/<type>/<input>.json`。重复相同 `(type, input)` 只保留第一份。

公共字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `schema` | int | 必须为 `1` |
| `kind` | str | 必须为 `"campaign_result"` |
| `type` | str | 已注册的结果类型 |
| `input` | str | 32 位小写 hex 候选串 |
| `digest` | str | 32 位小写 hex，必须等于 `MD5(input)` |
| `owner` | str | 提交节点 |
| `timestamp` | str | UTC ISO 8601 |
| `backend` | str? | 后端名称 |
| `shard` | str? | 分片 hex |
| `index_hex` | str? | 候选索引，32 位 hex |

当前注册类型（扩展方式见 §8）：

### `prefix_match`

额外字段：`target_k`（1..32）、`score`（0..32）。

校验：

- `digest == MD5(input)`；
- `score == common_prefix(input, digest)`；
- `score >= target_k`。

### `fixed_point`

不要求额外字段。校验：

- `digest == MD5(input)`；
- `digest == input`（即 `score == 32`）。

### `digest_equals_reverse`

不要求额外字段。校验：

- `digest == MD5(input)`；
- `digest == reverse(input)`（`input[::-1]`）。

注意：当前搜索后端（`walk` / CPU / OpenCL / Vulkan 内核）只计算公共前缀分数。
`prefix_match` 与 `fixed_point` 可在遍历中直接发现；`digest_equals_reverse` 这类非前缀
谓词需要后端/内核额外计算对应谓词，或在候选集合上单独扫描。仅靠现有前缀筛出的命中
无法保证发现所有逆序等属性。

## 7. 方案 B：PR + 校验 bot

当前采用 GitHub PR + 校验脚本/CI 的协作方式，不设在线协调服务：

1. 节点从 `campaign-state` 拉取最新状态（建议用独立 worktree，避免污染代码工作区）。
2. 节点在本地状态目录运行工具，产生/更新分片状态与结果文件。
3. 通过 `--hook` 或人工把改动 commit 到 PR 分支并 push。
4. 校验器运行：

   ```bash
   python campaign/tool.py validate --base-dir <base>/campaign --head-dir <head>/campaign
   ```

   检查：schema、路径一致、状态转移、租约冲突、`next_index`/`best` 单调、结果自校验、
   结果只增不改不删。
5. 校验通过后合并到 `campaign-state`。早期由维护者合并；信任建立后可让 bot 自动合并
   低风险状态更新。合并冲突时节点 rebase 最新状态后重试；若分片已被他人接管，停止并
   重新领取。

### 7.1 GitHub Action 校验

`.github/workflows/campaign-validate.yml` 在 PR 目标为 `campaign-state` 时触发，
使用只读 `GITHUB_TOKEN`（`permissions: contents: read`），不自动合并：

1. 把 PR 的 base SHA 检出到 `base/`，作为**可信校验器**来源；
2. 把 PR 的 merge ref（`refs/pull/<N>/merge`，即实际合入结果）检出到 `head/`，
   只将其作为数据读取，**不执行 head 中的任何代码**；
3. 运行：

   ```bash
   python3 base/campaign/tool.py validate --base-root base --head-root head
   ```

   先做整棵仓库树的路径范围校验（只允许 `campaign/state/shards/**` 与
   `campaign/results/**`），再执行 §7 的状态/结果/提案校验。

**代码同步例外**：校验器/workflow 在 `main` 更新后，从同仓库 `main` 分支向
`campaign-state` 发 PR，Action 检测到 `head.repo == github.repository` 且
`head.ref == main` 时，传入 `--allow-code-sync` 跳过路径范围限制，但仍校验
campaign 状态/结果提案。其他 PR 即使尝试改代码也会被拒绝；外部 fork 无法伪造该条件。

校验通过后合并仍由维护者确认；后续可升级为 bot 自动合并低风险状态更新。当前仓库已启用
Rulesets：`main` 与 `campaign-state` 均要求通过 PR 合入、禁止 force push/删除，
`bypass_actors` 为空；`campaign-state` 已把该 job（`validate`）设为必需检查，并开启
“要求分支在合并前保持最新”。Action 始终执行 base 分支（`campaign-state`）上的
`campaign/tool.py`，因此状态分支应保持校验器可用。

`--hook` 示例（在心跳/完成/释放后提交并推送当前 PR 分支；首次 claim 的状态会随第一次
heartbeat/finish/release 一并提交）：

```bash
python campaign/tool.py run \
  --state-dir ../md5fp-state/campaign \
  --owner my-node \
  --hook 'cd ../md5fp-state && git add campaign/state campaign/results && git commit -m "campaign($CAMPAIGN_ACTION): $CAMPAIGN_SHARD" && git push'
```

后续规模扩大后可替换为在线协调服务；账本 schema 与结果格式保持不变。

## 8. 结果类型扩展

1. 在 `campaign/protocol.py` 实现 verifier：`def verify_x(record) -> None`，不合法抛
   `ValidationError`。
2. 调用 `register_result_type("x_property", verify_x)` 注册。
3. 在本文档 §6 补充字段与校验规则，并补测试。
4. 校验 bot 只接受已注册类型；未知类型直接拒绝。
5. 若需要在全量遍历中自动发现新类型，同时需要给 `walk`/原生/GPU 内核增加谓词支持，
   否则只能对已有候选做离线复验。

## 9. 防伪造设计

### 9.1 结果

- 所有结果可**离线自校验**：重算 `MD5(input)` 并检查前缀/不动点/逆序条件；伪造需要找到
  真正的 MD5 原像性质，成本等价于真实搜索。
- 文件路径强制绑定 `(type, input)`；结果文件不可修改、不可删除；未知类型拒绝。
- PR 身份由 GitHub 账号/签名提交提供；每个结果由 bot 重新计算校验。
- 高分数结果（如 k>=12）会被优先人工/自动复核。

### 9.2 状态与 `done`

- `done` 无法用密码学严格证明“确实算完了整个 $2^{40}$ 区间”；主要依靠：
  - PR 身份与历史信誉；
  - 随机审计：维护者/bot 可随机抽查 `done` 分片，用 GPU 重算约 4.5 分钟对比；
  - 对声称的最高分/命中结果要求可复现命令或重算；
  - 速率限制与异常模式检测。
- 状态里的 `best` 也做自校验，伪造 `best` 会被拒绝。
- 可选增强（后续）：节点签名密钥（Ed25519 等）给状态记录加签名；CI 验证签名；按
  owner 维护信誉记录。

### 9.3 与比特币式方案的类比

可借鉴的是**只追加账本、首个合法领取胜出、结果自校验**；不需要工作量证明：
- PoW 用于在无身份环境下防女巫和排序，代价是巨大算力；
- 本项目的算力本来就用于搜索；用 GitHub 身份 + PR 校验 + 随机重算审计已能覆盖
  早期社区规模；
- 若未来开放匿名/大规模节点，可再加入节点签名、押金、随机审计挑战或独立协调服务。

## 10. 历史压缩与分支维护

- `campaign-state` 会长期增长：每个被触碰的分片约一个数百字节 JSON。稀疏账本下初始
  增长缓慢，但大规模后需要压缩。
- 状态分支与代码分离，合并策略简单：只允许 bot/维护者写入，PR 只改
  `campaign/state/shards/**` 与 `campaign/results/**`。
- 压缩策略：
  1. 定期（例如每季度或每 N 万次提交）在无开放 PR 的窗口生成**快照提交**：只包含当前
     全部状态与结果文件，替代大量历史提交；
  2. 快照前对旧分支打 tag 保留审计轨迹；
  3. 结果目录视为永久审计记录，保留每个结果文件；状态压缩后可只保留最新状态；
  4. 压缩操作由维护者执行，并在 commit message 中说明；节点只需重新 pull/rebase。
- 在压缩实现自动化前，手工执行并记录即可；协议不依赖 Git 历史，只依赖当前文件树。

## 11. 校验命令

```bash
# 校验一个状态根（schema + 所有结果）
python campaign/tool.py validate --state-dir ../md5fp-state/campaign

# 校验 base -> head 提案（bot / Action 使用；含整仓库路径范围检查）
python campaign/tool.py validate --base-root /tmp/base --head-root /tmp/head

# 只校验两个 campaign 数据目录（本地调试）
python campaign/tool.py validate --base-dir /tmp/base/campaign --head-dir /tmp/head/campaign

# 查看摘要
python campaign/tool.py status --state-dir ../md5fp-state/campaign --json
```
