# native/ —— C/C++/Rust 标量后端

三种原生实现共享同一个 C ABI，由 Python 侧通过 `ctypes` 加载：

```c
void md5fp_md5_hex(const uint8_t *data, size_t len, char out[33]);
void md5fp_md5_hex_batch(const uint8_t *data, size_t count, size_t stride, char *out);
```

- 单条：输出 32 位小写 hex + NUL 到 `out[33]`；
- 批量：`data` 为 `count` 个定长（`stride` 字节）输入，`out` 为 `count*32` 个字符（无 NUL 分隔）。

## 构建

```bash
python native/build.py            # 全部
python native/build.py --only c   # 只编译 C
python native/build.py --only cpp # 只编译 C++
python native/build.py --only rust
```

产物写入 `native/build/`（已被 `.gitignore` 忽略，不提交）：

| 目标 | 产物 | 后端名 |
|---|---|---|
| C (C99) | `libmd5fp_c.so` | `native_c` |
| C++（编译同一份 C 核心） | `libmd5fp_cpp.so` | `native_cpp` |
| Rust（cdylib，无第三方 crate） | `libmd5fp_rust.so` | `native_rust` |

macOS 产出 `.dylib`，Windows 产出 `.dll`（当前构建脚本主要验证 Linux/macOS）。

## 库查找顺序

`md5fp.backends.native` 依次查找：

1. 环境变量 `MD5FP_NATIVE_DIR` 指向的目录；
2. 仓库的 `native/build/`；
3. `sys.prefix/lib`；
4. 当前目录；
5. 交给系统动态链接器。

## 使用

```bash
md5fp backends                                  # 构建后应看到 native_c/cpp/rust
md5fp bench --backend all --trials 2000000      # 正确性 + 单条/批量吞吐
md5fp enumerate --k 10 --backend native_rust    # 显式选择
```

`auto` 会按 `priority` 选择：`native_rust` > `native_cpp` > `native_c` > `python`。
未构建的原生库不会被注册。

## 性能提示

原生标量实现是**朴素单缓冲**版本，单次调用还叠加了 ctypes 的 FFI 开销，
因此单条吞吐低于 `hashlib`（OpenSSL 的优化汇编）。批量 ABI 可以摊薄 FFI
开销，Rust 批量已略高于 `hashlib`。要真正加速搜索，需要：

1. 搜索层按批消费 `Backend.score_many`（Phase 3）；
2. 多缓冲/寄存器交织（multi-buffer）或 SIMD（Phase 3–4）。

当前阶段的目标是**正确的接口与可复现的基准**，不是立刻超越 OpenSSL。

## 正确性

- `tests/test_native_backends.py` 在库未构建时自动跳过；
- 所有后端都必须通过 `validate()`：与标准库 `hashlib` 逐字节一致；
- `md5fp bench` 会把 `correct` 写入结果。
