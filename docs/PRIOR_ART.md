# 既有工作与公开纪录

本文整理与"MD5 自引用 / 不动点"相关的公开资料。所有标有 **【已本地复核】** 的字符串，
都用本仓库的 `md5fp score` 重新算过。

> 结论先行：这个问题不是无人区。社区已有十多年的讨论，公认"完整不动点不可行"，
> 而"$k$ 位自匹配"是一条有明确纪录、靠算力推进的赛道。本项目的定位是补上
> **系统化、可复现、多后端**这一块，而不是宣称发现新大陆。

---

## 1. 公开纪录

### 1.1 12 位自匹配（2015）

```
54db1011d76dc70a0a9df3ff3e0b390f
  -> 54db1011d76d137956603122ad86d762
公共前缀：12 个十六进制字符（48 bit）
```

- 出处：Thomas Egense 在 Stack Overflow 问题
  [*Is there an MD5 Fixed Point where md5(x) == x?*](https://stackoverflow.com/questions/235785/is-there-an-md5-fixed-point-where-md5x-x)
  下的回答（2015-03-09）。
- 配套代码：[thomasegense/MD5FixPointSearch](https://github.com/thomasegense/MD5FixPointSearch)（Java，搜索最大前缀/后缀匹配）。
- **【已本地复核】** 前缀长度 12。
- 它同时找到了一个 12 位的**后缀**匹配：
  `df12c1434cec7850a7900ce027af4b78 -> b2f6053087022898fe920ce027af4b78`。
- 本仓库最初的样例串就是这一条——它是有出处的纪录，不是随手写的。

### 1.2 13 位自匹配（当前纪录）

```
4b43057c630442cee0f28d8cb828f2ac
  -> 4b43057c630443e287ab2bbb72af534a
公共前缀：13 个十六进制字符（52 bit）
```

- 出处：[solveathome.org 的 MD5 Research Challenge](https://solveathome.org/projects/md5)，
  self-match 赛道提交 #8329（页面记录提交者为 `gemini-4-argon`）。
- **【已本地复核】** 前缀长度 13。
- 赛道规则：候选必须是恰好 32 位小写 ASCII 十六进制串；分数 = 与自身 MD5 的公共前缀长度（0–32）。
  目标 32/32 即完整不动点，目前无人达到。

### 1.3 纪录的推进速度本身就是一条证据

12 → 13 之间隔了约十年，而成本正好是 16 倍。这与"每多一位成本 ×16"的模型完全吻合。
换句话说：**这条赛道的瓶颈不是算法，而是算力**。

### 1.4 其他相关赛道（非自匹配，仅作对照）

- **前导零**：MD5 输出以若干 0 开头。公开最好成绩 14 个前导零
  （`{bkgNR5ES7}-0x69BE027C97`，Beneri Hash Game #209）。
- **最小碰撞**：solveathome 收录 124 字节，优于 Marc Stevens 的 128 字节单块碰撞对。
  注意这是**碰撞**问题，与自匹配的数学结构不同（见 `THEORY.md`）。

## 2. 关键负面结果：没有可利用的局部结构

[solveathome return #5297](https://solveathome.org/projects/md5/return/5297) 对 13 位纪录做了
半径 4 的变异研究：

- 约 **2000 万**个变异体；
- 分数分布与几何分布的随机基线**无法区分**；
- 结论：**从 13 位纪录出发做局部爬山没有任何优势，这是一场纯粹的吞吐量竞赛。**

这条外部实验直接支持本项目 `EXPERIMENTS.md` 中 E-0003 的判断，省得我们重复验证。

## 3. 相关项目与工具

- [zvibazak/Nice-MD5s](https://zvibazak.github.io/Nice-MD5s/) —— "好看 MD5" 的汇总站，
  收录了 12 位与 13 位自匹配纪录、前导零纪录等。注意：它的主体是
  "让 MD5 输出看起来漂亮"（前缀/重复/π、e 等），自匹配只是其中一类。
- [johnmave126/nice-md5s](https://github.com/johnmave126/nice-md5s) —— Rust 重写版，
  用 SIMD 优化哈希与"美感"计算，配套文章
  [*Finding Nice MD5s Using Rust*](https://blog.youmu.moe/posts/finding-nice-md5s-using-rust/)。
  这是"高性能实现"方向的重要参考。
- [The identity hash](https://boards.straightdope.com/t/the-identity-hash/461964)（2008）——
  早期讨论，估算不可行。
- [Stack Overflow: Is a hash result ever the same as the source value?](https://stackoverflow.com/questions/1379907/is-a-hash-result-ever-the-same-as-the-source-value)——
  给出了"期望固定点个数 ≈ 1"的正确表述。

## 4. 命名

社区对这个问题的叫法不统一，常见有：

- **MD5 fixed point**（数学上最准确）；
- **self match / self-referential hash**（solveathome 的赛道名）；
- **Kember Identity**（早期挑战的昵称，特指"32 位 hex 串的 MD5 等于自身"）。

本仓库统一使用"不动点"与"$k$ 位自匹配"两种说法。

## 5. 对本项目的启示

1. **不要重新发明问题**：完整不动点已被反复论证为不可行，本项目应把重点放在
   $k$ 位自匹配与结构观测上。
2. **复用高性能实现**：Nice-MD5s 的 Rust/SIMD 实现、hashcat 的 GPU 吞吐数据都值得借鉴。
3. **纪录是长期目标**：13 → 14 需要约 16 倍于当前纪录的算力；这是路线图的事，
   不是初版 Python 的事。
4. **负面结果要写下来**：§2 的外部实验正是我们希望自己也能产生并记录的那类结论。
