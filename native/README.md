# native/ —— C/C++/Rust 标量与 Vulkan 后端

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
python native/build.py --only vulkan  # 需要 libvulkan-dev + glslang-tools + spirv-tools
```

产物写入 `native/build/`（已被 `.gitignore` 忽略，不提交）：

| 目标 | 产物 | 后端名 |
|---|---|---|
| C (C99) | `libmd5fp_c.so` | `native_c` |
| C++（编译同一份 C 核心） | `libmd5fp_cpp.so` | `native_cpp` |
| Rust（cdylib，无第三方 crate） | `libmd5fp_rust.so` | `native_rust` |
| Vulkan（GLSL → SPIR-V + C shim） | `libmd5fp_vulkan.so` | `vulkan` |

macOS 产出 `.dylib`，Windows 产出 `.dll`（当前构建脚本主要验证 Linux/macOS）。

## 实现路径

`md5fp_index_scores_batch` 在库内自动选择：

- **scalar**：一次处理一条消息；
- **multi-buffer**：8 路交错，填满流水线（C/Rust）；
- **AVX2**：x86 上 8 路 SIMD（C/C++/Rust）；
- **AVX-512F**：x86 上 16 路 SIMD（C/C++/Rust）。

可用环境变量 `MD5FP_IMPL=scalar|multibuffer|avx2|avx512` 强制某条路径，便于测试与基准；
未知值或不可用的路径会回退。

## Vulkan 后端

`native/vulkan/md5.comp` 由 `glslangValidator` 编译为 SPIR-V，`spirv-opt -O`
优化后嵌入 `native/vulkan/vulkan.c`；C shim 管理 Vulkan 实例/设备/管线，并
暴露 `md5fp_vulkan_run` / `md5fp_vulkan_read_scores` 给 Python。每 work-item
处理 8 个候选，`local_size=256`，workgroup 内归约出局部最大值。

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

`auto` 会按 `priority` 选择：`opencl`(40) > `vulkan`(39) > `native_rust`(30) >
`native_c`(20) > `native_cpp`(15) > `python`(0)。GPU 后端需要显式构建，未构建时不会注册。
未构建的原生库不会被注册。

## 性能

搜索层已按批消费，原生侧已有 8 路 multi-buffer 与 x86 AVX2。裸
`index_scores`（splitmix，10,000,000 次）：

| 后端 | scalar | multi-buffer | AVX2 | AVX-512 |
|---|---:|---:|---:|---:|
| C | 5.57 M/s | 8.05 M/s | 10.65 M/s | 11.47 M/s |
| Rust | 6.44 M/s | 6.99 M/s | 12.61 M/s | **13.58 M/s** |

完整 `enumerate`/`walk` 的批内 bookkeeping 已整批完成，实测约 12–13 M/s
（AVX-512），与裸评分基本同速。

GPU（Radeon 780M）16 批预取后完整搜索：OpenCL `walk`/`enumerate` 约
4.0/3.3–3.9 G/s；Vulkan `walk`/`enumerate` 约 2.3–2.5/2.25–2.47 G/s。
CPU+GPU 并行为负面结果（同一 APU 争功耗/频率）；剩余优化：ARM NEON/SVE、
RISC-V RVV。

## 正确性

- `tests/test_native_backends.py` 在库未构建时自动跳过；
- 所有后端都必须通过 `validate()`：与标准库 `hashlib` 逐字节一致；
- `md5fp bench` 会把 `correct` 写入结果。
