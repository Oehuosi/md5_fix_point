# MD5 是什么

> **一句话**：MD5 是一种把任意长度的数据映射成 128 位（16 字节）摘要的哈希函数；
> 摘要通常写成 32 位小写十六进制字符串。它由 Ron Rivest 于 1991 年设计，
> 曾是使用最广泛的摘要算法之一，如今**已不适合任何安全用途**，但仍广泛用于
> 校验、去重、缓存键等非对抗场景。

本文介绍 MD5 的定义、历史、算法细节、性质、用途与安全现状，并在最后说明
它为什么恰好是本仓库"不动点问题"的舞台。

---

## 1. 定义

$$
\mathrm{MD5}:\{0,1\}^{*}\to\{0,1\}^{128}
$$

- 输入：任意长度的字节串；
- 输出：固定 128 位，即 16 字节；
- 标准表示：16 字节按小端序解释为 4 个 32 位字，再逐字节写成
  **32 位小写十六进制字符串**。

例如：

```text
MD5("")      = d41d8cd98f00b204e9800998ecf8427e
MD5("hello") = 5d41402abc4b2a76b9719d911017c592
```

注意：这里的输入是**字节**。`MD5("hello")` 指的是对 ASCII 字节
`68 65 6c 6c 6f` 求摘要。如果代码里先取一个 32 位十六进制字符串、再把它
解码成 16 字节去哈希，结果会完全不同——这是最常见的误区之一（见 §8）。

## 2. 历史

| 时间 | 事件 |
|---|---|
| 1989–1990 | Ron Rivest 设计 MD2、MD4 |
| 1991 | Rivest 发布 MD5，作为 MD4 的加强版 |
| 1992 | RFC 1321 正式描述 MD5 |
| 1996 | Dobbertin 在 MD5 压缩函数中发现碰撞 |
| 2004 | 王小云等人在 CRYPTO 2004 宣布**完整 MD5 碰撞**，可在数小时内构造 |
| 2005–2007 | 碰撞构造时间降到分钟级；出现 chosen-prefix 碰撞 |
| 2008 | 利用 MD5 碰撞伪造 CA 证书的 "Rogue CA" 事件 |
| 2012 | 恶意软件 Flame 利用 MD5 碰撞伪造微软签名 |
| 至今 | 普通笔记本可在**秒级**构造 MD5 碰撞；MD5 被主流安全标准弃用 |

设计目标（1991 年）：速度快、实现简单、在当时算力下抗碰撞。
这些目标在 2004 年被证明无法同时满足。

## 3. 算法

### 3.1 总体结构：Merkle–Damgård

MD5 采用 Merkle–Damgård 迭代结构：

1. **填充**：在消息后追加 `0x80`，再补若干个 `0x00`，使总长度
   $\equiv 56 \pmod{64}$；最后追加 8 字节小端序的**原始比特长度**。
2. **分块**：填充后长度为 64 字节的整数倍，逐块处理。
3. **状态**：维护 128 位状态，初始化为

$$
A_0=\texttt{0x67452301},\quad
B_0=\texttt{0xefcdab89},\quad
C_0=\texttt{0x98badcfe},\quad
D_0=\texttt{0x10325476}
$$

4. **压缩**：每个 512 位块 $M$ 与当前状态 $(A,B,C,D)$ 经过 64 步运算，
   得到新的状态。
5. **输出**：所有块处理完后，把最终状态按小端序写成 16 字节。

这种结构有一个重要性质：**长度扩展攻击**——知道 $H(m)$ 和 $|m|$，
无需知道 $m$ 就能计算 $H(m \,\|\, \text{padding} \,\|\, m')$。
这也是 HMAC 存在的原因之一。

### 3.2 单块压缩函数

每个 512 位块先拆成 16 个 32 位小端字 $M_0,\dots,M_{15}$。
压缩函数共 64 步，分四轮，每轮 16 步。

四个非线性函数（按轮次使用）：

$$
\begin{aligned}
F(B,C,D) &= (B\land C)\lor(\lnot B\land D) \\
G(B,C,D) &= (B\land D)\lor(C\land\lnot D) \\
H(B,C,D) &= B\oplus C\oplus D \\
I(B,C,D) &= C\oplus(B\lor\lnot D)
\end{aligned}
$$

常数表 $T$：

$$
T_i=\left\lfloor 2^{32}\cdot\left|\sin(i+1)\right|\right\rfloor,\qquad i=0,\dots,63
$$

每步运算（所有加法模 $2^{32}$）：

$$
a \leftarrow b + \big(a + f(b,c,d) + M_k + T_i\big)^{\lll s}
$$

其中 $\lll s$ 是 32 位左循环移位。四个寄存器在每一步之间轮转。

**每轮的位移量与消息下标：**

| 轮次 | $f$ | 位移 $s$ | 消息下标 $k$ |
|---|---|---|---|
| 1（步 0–15） | $F$ | 7, 12, 17, 22（循环） | $i$ |
| 2（步 16–31） | $G$ | 5, 9, 14, 20（循环） | $(5i+1)\bmod 16$ |
| 3（步 32–47） | $H$ | 4, 11, 16, 23（循环） | $(3i+5)\bmod 16$ |
| 4（步 48–63） | $I$ | 6, 10, 15, 21（循环） | $(7i)\bmod 16$ |

每轮结束后把结果累加到全局状态：$A_0 \mathrel{+}= A$，其余同理。

### 3.3 参考实现（教学用）

下面的纯 Python 实现与标准 MD5 逐字节一致，仅用于说明算法，
**不要**在生产环境使用它（速度与安全性都不如标准库）：

```python
import math
import struct

_S = [7, 12, 17, 22] * 4 + [5, 9, 14, 20] * 4 \
   + [4, 11, 16, 23] * 4 + [6, 10, 15, 21] * 4
_K = [int(abs(math.sin(i + 1)) * (1 << 32)) & 0xFFFFFFFF for i in range(64)]
_INIT = [0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476]
_M32 = 0xFFFFFFFF


def _rotl(x, n):
    return ((x << n) | (x >> (32 - n))) & _M32


def md5_raw(message: bytes) -> bytes:
    msg = bytearray(message)
    bit_len = (len(message) * 8) & 0xFFFFFFFFFFFFFFFF
    msg.append(0x80)
    while len(msg) % 64 != 56:
        msg.append(0)
    msg += struct.pack("<Q", bit_len)

    a0, b0, c0, d0 = _INIT
    for off in range(0, len(msg), 64):
        M = struct.unpack("<16I", msg[off:off + 64])
        A, B, C, D = a0, b0, c0, d0
        for i in range(64):
            if i < 16:
                f = (B & C) | (~B & D)
                g = i
            elif i < 32:
                f = (D & B) | (~D & C)
                g = (5 * i + 1) % 16
            elif i < 48:
                f = B ^ C ^ D
                g = (3 * i + 5) % 16
            else:
                f = C ^ (B | ~D)
                g = (7 * i) % 16
            f = (f + A + _K[i] + M[g]) & _M32
            A, D, C = D, C, B
            B = (B + _rotl(f, _S[i])) & _M32
        a0 = (a0 + A) & _M32
        b0 = (b0 + B) & _M32
        c0 = (c0 + C) & _M32
        d0 = (d0 + D) & _M32

    return struct.pack("<4I", a0, b0, c0, d0)


def md5_hex(message: bytes) -> str:
    return md5_raw(message).hex()
```

用标准库验证：

```python
import hashlib
assert md5_hex(b"") == "d41d8cd98f00b204e9800998ecf8427e"
assert md5_hex(b"hello") == "5d41402abc4b2a76b9719d911017c592"
assert md5_hex(b"hello") == hashlib.md5(b"hello").hexdigest()
```

## 4. 性质

| 性质 | 说明 | 现状 |
|---|---|---|
| **确定性** | 同一输入永远得到同一输出 | 成立 |
| **定长输出** | 任意长度输入 → 128 位输出 | 成立 |
| **雪崩效应** | 输入改 1 位，输出约一半比特改变 | 成立 |
| **单向性（原像抗性）** | 给定 $y$ 难以找 $x$ 使 $\mathrm{MD5}(x)=y$ | 仍约为 $2^{128}$ |
| **第二原像抗性** | 给定 $x$，难找 $x'\ne x$ 使 $\mathrm{MD5}(x')=\mathrm{MD5}(x)$ | 约 $2^{123}$ |
| **碰撞抗性** | 难以找 $x\ne x'$ 使 $\mathrm{MD5}(x)=\mathrm{MD5}(x')$ | **已破**，秒级 |

输出分布：在非对抗场景下通常近似均匀，但这只是**统计假设**，不是定理。
本仓库的 `docs/THEORY.md` 把它明确标为"假设 A"。

## 5. 用途

### 5.1 仍然合理的用法

- **完整性校验**：下载文件的校验和、传输校验（防意外损坏，不防恶意篡改）；
- **内容寻址 / 去重**：用摘要作为内容标识（如缓存键、对象存储键）；
- **非安全场景的快速散列**：哈希表键、索引分片等。

### 5.2 不应该再用的用法

- **数字签名**：碰撞可被用于伪造签名内容；
- **证书 / 公钥基础设施**：Rogue CA、Flame 都是真实案例；
- **口令存储**：MD5 太快，不适合抗暴力破解，应使用 Argon2id、bcrypt、scrypt
  等**慢哈希**并加盐；
- **任何需要抗碰撞的安全协议**。

### 5.3 现代替代

| 场景 | 推荐 |
|---|---|
| 通用摘要 | SHA-256、SHA-3、BLAKE3 |
| 口令 | Argon2id、bcrypt、scrypt |
| 消息认证 | HMAC-SHA-256 |

## 6. 与本仓库的关系

本仓库研究的问题是：**是否存在 $x$，使 $\mathrm{MD5}(x)$ 的十六进制表示恰好等于 $x$？**

之所以能把它写成有限集合上的映射，正是因为 MD5 的输出形式是 32 位小写
十六进制字符串。定义

$$
H=\{0\text{–}9,a\text{–}f\}^{32},\qquad |H|=16^{32}=2^{128}
$$

$$
f:H\to H,\qquad f(x)=\operatorname{hexdigest}\big(\mathrm{MD5}(\mathrm{ascii}(x))\big)
$$

注意 $f$ 哈希的是 **32 字节的 ASCII 文本**，不是把它解码成 16 字节。
于是"不动点"就是 $f(x)=x$，"$k$ 位自匹配"就是 $x$ 与 $f(x)$ 的前 $k$ 个
十六进制字符相同。

MD5 在这里扮演的角色是：**一个把 128 位空间映射回自身、且行为近似随机**的函数。
完整推导见 [`THEORY.md`](THEORY.md)。

## 7. 安全现状小结

- MD5 的**碰撞抗性已完全失效**：普通机器秒级构造碰撞；
- 它的**原像抗性**没有已知的实际攻击，仍约为 $2^{128}$；
- 因此"找 MD5 不动点"的困难来自**空间大小**，而不是"MD5 被攻破"；
- 换句话说：攻破 MD5 的是碰撞，不是原像；本仓库研究的正是原像侧的自引用问题。

## 8. 常见误区

1. **"MD5 加密"**：MD5 不是加密，没有密钥，不可逆。它是哈希/摘要。
2. **哈希十六进制串 vs 哈希原始字节**：`MD5("616263")` 与
   `MD5(bytes.fromhex("616263"))` 完全不同。本仓库用的是前者
   （输入是 32 字节 ASCII 文本）。
3. **加盐就能安全存口令**：盐只防彩虹表，MD5 仍然太快；应换慢哈希。
4. **"MD5 已完全不可用"**：作为非安全校验和仍然可以；作为安全原语不行。
5. **长度扩展**：知道 $H(m)$ 即可计算 $H(m\|\text{pad}\|m')$，不要用
   $H(k\|m)$ 当 MAC。
6. **FIPS 环境**：某些 OpenSSL 构建在 FIPS 模式下禁止 MD5，
   Python 需要 `hashlib.md5(data, usedforsecurity=False)`。本仓库的
   `md5fp.core.md5_hex` 已处理这一点。

## 9. 参考资料

- RFC 1321, *The MD5 Message-Digest Algorithm* —
  <https://www.rfc-editor.org/rfc/rfc1321>
- X. Wang, D. Feng, X. Lai, H. Yu, *Collisions for Hash Functions MD4, MD5,
  HAVAL-128 and RIPEMD*, CRYPTO 2004.
- M. Stevens, *Attacks on Hash Functions and Applications*, 博士论文.
- Wikipedia: *MD5* — <https://en.wikipedia.org/wiki/MD5>
