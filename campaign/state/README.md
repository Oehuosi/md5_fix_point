# campaign/state

本目录是 campaign 状态数据的占位说明。真实社区账本位于独立的
`campaign-state` 分支，其布局为：

```text
campaign/state/shards/<shard hex 前 2 位>/<其余 hex>.json
```

每个被节点触碰过的分片一个 JSON 文件，不预分配全空间。字段、状态转移、租约与 PR
校验规则见 [`../CONTRACTS.md`](../CONTRACTS.md)。

本地运行时 `campaign/state/.locks/` 会出现在状态目录下，仅用于进程互斥，不应提交。
