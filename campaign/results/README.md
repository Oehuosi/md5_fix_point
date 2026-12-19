# campaign/results

本目录是 campaign 结果数据的占位说明。真实社区结果位于独立的
`campaign-state` 分支，其布局为：

```text
campaign/results/<type>/<input 32 位 hex>.json
```

每个 `(type, input)` 只保留第一份，文件不可修改、不可删除；每个结果都可离线重算
MD5 校验。当前类型：`prefix_match`、`fixed_point`、`digest_equals_reverse`。扩展方式与
字段规则见 [`../CONTRACTS.md`](../CONTRACTS.md) §6/§8。
