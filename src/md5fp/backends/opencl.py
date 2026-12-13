"""OpenCL 后端（ctypes 动态加载，无第三方 Python 依赖）。

设计目标与原生 CPU 后端一致：把"索引 → 候选串 → MD5 → 前缀分数"整条链路
放到设备上，只回传每个索引的 1 字节分数。当前实现：

- ``index_scores(start_index, count, mode, seed)``：counter / splitmix；
- 候选生成、单块 MD5、前缀比较均在 OpenCL C 内核中完成；
- 自动批量默认 1 MiB（``preferred_batch_size``），摊薄 kernel 启动开销；
- 设备选择：默认第一个 GPU；``MD5FP_OPENCL_DEVICE`` 可指定设备序号。

``digest_hex`` 仍委托给标准库，用于通用接口与正确性对拍；搜索热路径走
``index_scores``。运行时（如 Mesa Rusticl）不可用时，后端不会注册。
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import threading
from functools import lru_cache
from typing import Optional

from .base import Backend
from .python import PythonBackend

__all__ = ["OpenCLBackend", "opencl_available"]

_MASK64 = (1 << 64) - 1
_DOMAIN_SIZE = 1 << 128

# ---- OpenCL 常量 ---------------------------------------------------------

CL_SUCCESS = 0
CL_DEVICE_TYPE_GPU = 1 << 2
CL_DEVICE_TYPE_ALL = 0xFFFFFFFF
CL_MEM_READ_WRITE = 1 << 0
CL_MEM_WRITE_ONLY = 1 << 1
CL_TRUE = 1

CL_DEVICE_NAME = 0x102B
CL_DEVICE_VERSION = 0x102F
CL_PLATFORM_NAME = 0x0902
CL_PLATFORM_VERSION = 0x0901
CL_PROGRAM_BUILD_LOG = 0x1183

cl_int = ctypes.c_int
cl_uint = ctypes.c_uint
cl_ulong = ctypes.c_uint64
cl_bitfield = ctypes.c_uint64
cl_device_type = cl_bitfield
cl_platform_id = ctypes.c_void_p
cl_device_id = ctypes.c_void_p
cl_context = ctypes.c_void_p
cl_command_queue = ctypes.c_void_p
cl_program = ctypes.c_void_p
cl_kernel = ctypes.c_void_p
cl_mem = ctypes.c_void_p

_LOCAL_SIZE = 64
_REDUCE_LOCAL = 256
_REDUCE_GROUPS = 256

# ---- 内核 ----------------------------------------------------------------

_KERNEL_TEMPLATE = r"""

static inline uint rotl32(uint x, uint n) {
    return (x << n) | (x >> (32u - n));
}

static inline uint hex_ascii(uint v) {
    return 0x30u + (v & 0x0Fu) + (((v & 0x0Fu) > 9u) ? 0x27u : 0u);
}

static inline uint pack4(uint n0, uint n1, uint n2, uint n3) {
    return hex_ascii(n0) | (hex_ascii(n1) << 8)
         | (hex_ascii(n2) << 16) | (hex_ascii(n3) << 24);
}

static inline ulong splitmix64(ulong x) {
    x += 0x9E3779B97F4A7C15UL;
    ulong z = x;
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9UL;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBUL;
    return z ^ (z >> 31);
}

#define F(b, c, d) (((b) & (c)) | (~(b) & (d)))
#define G(b, c, d) (((d) & (b)) | (~(d) & (c)))
#define H(b, c, d) ((b) ^ (c) ^ (d))
#define I(b, c, d) ((c) ^ ((b) | ~(d)))
#define STEP(f, a, b, c, d, x, t, s) do { \
    (a) += f((b), (c), (d)) + (x) + (t); \
    (a) = rotl32((a), (s)); \
    (a) += (b); \
} while (0)

// UNROLL 个连续索引在每个 work-item 内并行处理，提供指令级并行。
__kernel void md5fp_index_scores(
    __global uchar *out,
    ulong start_hi,
    ulong start_lo,
    ulong seed,
    uint mode,
    ulong count,
    __global uint *group_max)
{
    ulong base = (ulong)get_global_id(0) * (ulong)UNROLL;

    uint m[UNROLL * 16];
    uint A[UNROLL];
    uint B[UNROLL];
    uint C[UNROLL];
    uint D[UNROLL];
    uint H0[UNROLL];
    uint H1[UNROLL];
    uint L0[UNROLL];
    uint L1[UNROLL];

    const uint a_init = 0x67452301u;
    const uint b_init = 0xefcdab89u;
    const uint c_init = 0x98badcfeu;
    const uint d_init = 0x10325476u;

#pragma unroll
    for (int u = 0; u < UNROLL; ++u) {
        ulong idx = base + (ulong)u;
        ulong idx_lo = start_lo + idx;
        ulong idx_hi = start_hi + ((idx_lo < start_lo) ? 1UL : 0UL);
        ulong vhi;
        ulong vlo;
        if (mode == 0u) {
            vhi = idx_hi;
            vlo = idx_lo;
        } else {
            vhi = splitmix64(idx_hi ^ seed);
            vlo = splitmix64(idx_lo);
        }

        uint h0 = (uint)(vhi >> 32);
        uint h1 = (uint)vhi;
        uint l0 = (uint)(vlo >> 32);
        uint l1 = (uint)vlo;
        H0[u] = h0;
        H1[u] = h1;
        L0[u] = l0;
        L1[u] = l1;

        uint *mm = m + u * 16;
        mm[0] = pack4(h0 >> 28, h0 >> 24, h0 >> 20, h0 >> 16);
        mm[1] = pack4(h0 >> 12, h0 >> 8,  h0 >> 4,  h0);
        mm[2] = pack4(h1 >> 28, h1 >> 24, h1 >> 20, h1 >> 16);
        mm[3] = pack4(h1 >> 12, h1 >> 8,  h1 >> 4,  h1);
        mm[4] = pack4(l0 >> 28, l0 >> 24, l0 >> 20, l0 >> 16);
        mm[5] = pack4(l0 >> 12, l0 >> 8,  l0 >> 4,  l0);
        mm[6] = pack4(l1 >> 28, l1 >> 24, l1 >> 20, l1 >> 16);
        mm[7] = pack4(l1 >> 12, l1 >> 8,  l1 >> 4,  l1);
        mm[8] = 0x00000080u;
        mm[9] = 0u;
        mm[10] = 0u;
        mm[11] = 0u;
        mm[12] = 0u;
        mm[13] = 0u;
        mm[14] = 256u;  // 32 字节 = 256 bit
        mm[15] = 0u;

        A[u] = a_init;
        B[u] = b_init;
        C[u] = c_init;
        D[u] = d_init;
    }

#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(F, A[u], B[u], C[u], D[u], m[u * 16 + 0], 0xd76aa478u, 7);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(F, D[u], A[u], B[u], C[u], m[u * 16 + 1], 0xe8c7b756u, 12);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(F, C[u], D[u], A[u], B[u], m[u * 16 + 2], 0x242070dbu, 17);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(F, B[u], C[u], D[u], A[u], m[u * 16 + 3], 0xc1bdceeeu, 22);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(F, A[u], B[u], C[u], D[u], m[u * 16 + 4], 0xf57c0fafu, 7);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(F, D[u], A[u], B[u], C[u], m[u * 16 + 5], 0x4787c62au, 12);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(F, C[u], D[u], A[u], B[u], m[u * 16 + 6], 0xa8304613u, 17);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(F, B[u], C[u], D[u], A[u], m[u * 16 + 7], 0xfd469501u, 22);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(F, A[u], B[u], C[u], D[u], m[u * 16 + 8], 0x698098d8u, 7);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(F, D[u], A[u], B[u], C[u], m[u * 16 + 9], 0x8b44f7afu, 12);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(F, C[u], D[u], A[u], B[u], m[u * 16 + 10], 0xffff5bb1u, 17);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(F, B[u], C[u], D[u], A[u], m[u * 16 + 11], 0x895cd7beu, 22);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(F, A[u], B[u], C[u], D[u], m[u * 16 + 12], 0x6b901122u, 7);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(F, D[u], A[u], B[u], C[u], m[u * 16 + 13], 0xfd987193u, 12);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(F, C[u], D[u], A[u], B[u], m[u * 16 + 14], 0xa679438eu, 17);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(F, B[u], C[u], D[u], A[u], m[u * 16 + 15], 0x49b40821u, 22);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(G, A[u], B[u], C[u], D[u], m[u * 16 + 1], 0xf61e2562u, 5);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(G, D[u], A[u], B[u], C[u], m[u * 16 + 6], 0xc040b340u, 9);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(G, C[u], D[u], A[u], B[u], m[u * 16 + 11], 0x265e5a51u, 14);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(G, B[u], C[u], D[u], A[u], m[u * 16 + 0], 0xe9b6c7aau, 20);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(G, A[u], B[u], C[u], D[u], m[u * 16 + 5], 0xd62f105du, 5);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(G, D[u], A[u], B[u], C[u], m[u * 16 + 10], 0x02441453u, 9);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(G, C[u], D[u], A[u], B[u], m[u * 16 + 15], 0xd8a1e681u, 14);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(G, B[u], C[u], D[u], A[u], m[u * 16 + 4], 0xe7d3fbc8u, 20);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(G, A[u], B[u], C[u], D[u], m[u * 16 + 9], 0x21e1cde6u, 5);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(G, D[u], A[u], B[u], C[u], m[u * 16 + 14], 0xc33707d6u, 9);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(G, C[u], D[u], A[u], B[u], m[u * 16 + 3], 0xf4d50d87u, 14);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(G, B[u], C[u], D[u], A[u], m[u * 16 + 8], 0x455a14edu, 20);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(G, A[u], B[u], C[u], D[u], m[u * 16 + 13], 0xa9e3e905u, 5);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(G, D[u], A[u], B[u], C[u], m[u * 16 + 2], 0xfcefa3f8u, 9);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(G, C[u], D[u], A[u], B[u], m[u * 16 + 7], 0x676f02d9u, 14);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(G, B[u], C[u], D[u], A[u], m[u * 16 + 12], 0x8d2a4c8au, 20);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(H, A[u], B[u], C[u], D[u], m[u * 16 + 5], 0xfffa3942u, 4);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(H, D[u], A[u], B[u], C[u], m[u * 16 + 8], 0x8771f681u, 11);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(H, C[u], D[u], A[u], B[u], m[u * 16 + 11], 0x6d9d6122u, 16);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(H, B[u], C[u], D[u], A[u], m[u * 16 + 14], 0xfde5380cu, 23);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(H, A[u], B[u], C[u], D[u], m[u * 16 + 1], 0xa4beea44u, 4);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(H, D[u], A[u], B[u], C[u], m[u * 16 + 4], 0x4bdecfa9u, 11);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(H, C[u], D[u], A[u], B[u], m[u * 16 + 7], 0xf6bb4b60u, 16);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(H, B[u], C[u], D[u], A[u], m[u * 16 + 10], 0xbebfbc70u, 23);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(H, A[u], B[u], C[u], D[u], m[u * 16 + 13], 0x289b7ec6u, 4);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(H, D[u], A[u], B[u], C[u], m[u * 16 + 0], 0xeaa127fau, 11);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(H, C[u], D[u], A[u], B[u], m[u * 16 + 3], 0xd4ef3085u, 16);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(H, B[u], C[u], D[u], A[u], m[u * 16 + 6], 0x04881d05u, 23);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(H, A[u], B[u], C[u], D[u], m[u * 16 + 9], 0xd9d4d039u, 4);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(H, D[u], A[u], B[u], C[u], m[u * 16 + 12], 0xe6db99e5u, 11);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(H, C[u], D[u], A[u], B[u], m[u * 16 + 15], 0x1fa27cf8u, 16);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(H, B[u], C[u], D[u], A[u], m[u * 16 + 2], 0xc4ac5665u, 23);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(I, A[u], B[u], C[u], D[u], m[u * 16 + 0], 0xf4292244u, 6);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(I, D[u], A[u], B[u], C[u], m[u * 16 + 7], 0x432aff97u, 10);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(I, C[u], D[u], A[u], B[u], m[u * 16 + 14], 0xab9423a7u, 15);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(I, B[u], C[u], D[u], A[u], m[u * 16 + 5], 0xfc93a039u, 21);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(I, A[u], B[u], C[u], D[u], m[u * 16 + 12], 0x655b59c3u, 6);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(I, D[u], A[u], B[u], C[u], m[u * 16 + 3], 0x8f0ccc92u, 10);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(I, C[u], D[u], A[u], B[u], m[u * 16 + 10], 0xffeff47du, 15);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(I, B[u], C[u], D[u], A[u], m[u * 16 + 1], 0x85845dd1u, 21);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(I, A[u], B[u], C[u], D[u], m[u * 16 + 8], 0x6fa87e4fu, 6);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(I, D[u], A[u], B[u], C[u], m[u * 16 + 15], 0xfe2ce6e0u, 10);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(I, C[u], D[u], A[u], B[u], m[u * 16 + 6], 0xa3014314u, 15);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(I, B[u], C[u], D[u], A[u], m[u * 16 + 13], 0x4e0811a1u, 21);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(I, A[u], B[u], C[u], D[u], m[u * 16 + 4], 0xf7537e82u, 6);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(I, D[u], A[u], B[u], C[u], m[u * 16 + 11], 0xbd3af235u, 10);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(I, C[u], D[u], A[u], B[u], m[u * 16 + 2], 0x2ad7d2bbu, 15);
}
#pragma unroll
for (int u = 0; u < UNROLL; ++u) {
    STEP(I, B[u], C[u], D[u], A[u], m[u * 16 + 9], 0xeb86d391u, 21);
}

    uint item_max = 0u;
#pragma unroll
    for (int u = 0; u < UNROLL; ++u) {
        ulong idx = base + (ulong)u;
        if (idx >= count) {
            continue;
        }
        uint a = A[u] + a_init;
        uint b = B[u] + b_init;
        uint c = C[u] + c_init;
        uint d = D[u] + d_init;
        uint h0 = H0[u];
        uint h1 = H1[u];
        uint l0 = L0[u];
        uint l1 = L1[u];

        uchar score = 0u;
        for (int i = 0; i < 32; ++i) {
            uint w = (i < 8) ? a : (i < 16) ? b : (i < 24) ? c : d;
            uint j = (uint)i & 7u;
            uint byte = (w >> (8u * (j >> 1))) & 0xFFu;
            uint dn = (i & 1) ? (byte & 0x0Fu) : (byte >> 4);
            uint cn;
            if (i < 8) {
                cn = (h0 >> (28 - 4 * i)) & 0x0Fu;
            } else if (i < 16) {
                cn = (h1 >> (28 - 4 * (i - 8))) & 0x0Fu;
            } else if (i < 24) {
                cn = (l0 >> (28 - 4 * (i - 16))) & 0x0Fu;
            } else {
                cn = (l1 >> (28 - 4 * (i - 24))) & 0x0Fu;
            }
            if (cn != dn) {
                break;
            }
            score++;
        }
        out[idx] = score;
        if (score > item_max) {
            item_max = score;
        }
    }

    // 每个 workgroup 归约出一个最大值，避免主机/第二个内核重扫整批分数。
    __local uint scratch[SCORE_LOCAL];
    uint lid = (uint)get_local_id(0);
    uint lsize = (uint)get_local_size(0);
    scratch[lid] = item_max;
    barrier(CLK_LOCAL_MEM_FENCE);
    for (uint step = lsize >> 1; step > 0u; step >>= 1) {
        if (lid < step) {
            uint other = scratch[lid + step];
            if (other > scratch[lid]) {
                scratch[lid] = other;
            }
        }
        barrier(CLK_LOCAL_MEM_FENCE);
    }
    if (lid == 0u) {
        group_max[get_group_id(0)] = scratch[0];
    }
}
"""

_REDUCE_KERNEL = r"""
#define REDUCE_LOCAL 256

// 多 workgroup 归约：输入是 score 内核写出的 per-group 最大值（uint）。
__kernel void md5fp_max_u32(
    __global const uint *values,
    ulong count,
    __global uint *group_max,
    uint out_offset)
{
    uint lid = (uint)get_local_id(0);
    uint lsize = (uint)get_local_size(0);
    uint group = (uint)get_group_id(0);
    ulong gid = (ulong)get_global_id(0);
    ulong stride = (ulong)get_global_size(0);
    __local uint scratch[REDUCE_LOCAL];

    uint local_max = 0u;
    for (ulong i = gid; i < count; i += stride) {
        uint v = values[i];
        if (v > local_max) {
            local_max = v;
        }
    }
    scratch[lid] = local_max;
    barrier(CLK_LOCAL_MEM_FENCE);

    for (uint step = lsize >> 1; step > 0u; step >>= 1) {
        if (lid < step) {
            uint other = scratch[lid + step];
            if (other > scratch[lid]) {
                scratch[lid] = other;
            }
        }
        barrier(CLK_LOCAL_MEM_FENCE);
    }
    if (lid == 0u) {
        group_max[out_offset + group] = scratch[0];
    }
}
"""


def _check(lib: ctypes.CDLL, status: int, what: str) -> None:
    if status != CL_SUCCESS:
        raise RuntimeError(f"OpenCL {what} 失败：错误码 {status}")


def _declare(lib: ctypes.CDLL) -> None:
    lib.clGetPlatformIDs.argtypes = [
        cl_uint,
        ctypes.POINTER(cl_platform_id),
        ctypes.POINTER(cl_uint),
    ]
    lib.clGetPlatformIDs.restype = cl_int
    lib.clGetDeviceIDs.argtypes = [
        cl_platform_id,
        cl_device_type,
        cl_uint,
        ctypes.POINTER(cl_device_id),
        ctypes.POINTER(cl_uint),
    ]
    lib.clGetDeviceIDs.restype = cl_int
    lib.clGetDeviceInfo.argtypes = [
        cl_device_id,
        cl_uint,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    lib.clGetDeviceInfo.restype = cl_int
    lib.clGetPlatformInfo.argtypes = [
        cl_platform_id,
        cl_uint,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    lib.clGetPlatformInfo.restype = cl_int
    lib.clCreateContext.argtypes = [
        ctypes.c_void_p,
        cl_uint,
        ctypes.POINTER(cl_device_id),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(cl_int),
    ]
    lib.clCreateContext.restype = cl_context
    if hasattr(lib, "clCreateCommandQueueWithProperties"):
        lib.clCreateCommandQueueWithProperties.argtypes = [
            cl_context,
            cl_device_id,
            ctypes.c_void_p,
            ctypes.POINTER(cl_int),
        ]
        lib.clCreateCommandQueueWithProperties.restype = cl_command_queue
    else:  # pragma: no cover - 老 loader
        lib.clCreateCommandQueue.argtypes = [
            cl_context,
            cl_device_id,
            cl_bitfield,
            ctypes.POINTER(cl_int),
        ]
        lib.clCreateCommandQueue.restype = cl_command_queue
    lib.clCreateProgramWithSource.argtypes = [
        cl_context,
        cl_uint,
        ctypes.POINTER(ctypes.c_char_p),
        ctypes.POINTER(ctypes.c_size_t),
        ctypes.POINTER(cl_int),
    ]
    lib.clCreateProgramWithSource.restype = cl_program
    lib.clBuildProgram.argtypes = [
        cl_program,
        cl_uint,
        ctypes.POINTER(cl_device_id),
        ctypes.c_char_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    lib.clBuildProgram.restype = cl_int
    lib.clGetProgramBuildInfo.argtypes = [
        cl_program,
        cl_device_id,
        cl_uint,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    lib.clGetProgramBuildInfo.restype = cl_int
    lib.clCreateKernel.argtypes = [
        cl_program,
        ctypes.c_char_p,
        ctypes.POINTER(cl_int),
    ]
    lib.clCreateKernel.restype = cl_kernel
    lib.clCreateBuffer.argtypes = [
        cl_context,
        cl_bitfield,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.POINTER(cl_int),
    ]
    lib.clCreateBuffer.restype = cl_mem
    lib.clReleaseMemObject.argtypes = [cl_mem]
    lib.clReleaseMemObject.restype = cl_int
    lib.clSetKernelArg.argtypes = [
        cl_kernel,
        cl_uint,
        ctypes.c_size_t,
        ctypes.c_void_p,
    ]
    lib.clSetKernelArg.restype = cl_int
    lib.clEnqueueNDRangeKernel.argtypes = [
        cl_command_queue,
        cl_kernel,
        cl_uint,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_size_t),
        ctypes.POINTER(ctypes.c_size_t),
        cl_uint,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    lib.clEnqueueNDRangeKernel.restype = cl_int
    lib.clEnqueueReadBuffer.argtypes = [
        cl_command_queue,
        cl_mem,
        cl_uint,
        ctypes.c_size_t,
        ctypes.c_size_t,
        ctypes.c_void_p,
        cl_uint,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    lib.clEnqueueReadBuffer.restype = cl_int
    lib.clFinish.argtypes = [cl_command_queue]
    lib.clFinish.restype = cl_int


@lru_cache(maxsize=1)
def _load_library() -> Optional[ctypes.CDLL]:
    candidates = [ctypes.util.find_library("OpenCL"), "libOpenCL.so.1", "libOpenCL.so"]
    seen = set()
    for name in candidates:
        if not name or name in seen:
            continue
        seen.add(name)
        try:
            lib = ctypes.CDLL(name)
        except OSError:
            continue
        _declare(lib)
        return lib
    return None


def _info_string(lib, getter, handle, param: int) -> str:
    size = ctypes.c_size_t()
    if getter(handle, param, 0, None, ctypes.byref(size)) != CL_SUCCESS or not size.value:
        return ""
    buffer = ctypes.create_string_buffer(size.value)
    if getter(handle, param, size, buffer, None) != CL_SUCCESS:
        return ""
    return buffer.value.decode("utf-8", "replace")


@lru_cache(maxsize=1)
def _select_device() -> Optional[dict]:
    """选择第一个 GPU 设备；没有 GPU 时退回第一个设备。"""
    lib = _load_library()
    if lib is None:
        return None

    count = cl_uint()
    if lib.clGetPlatformIDs(0, None, ctypes.byref(count)) != CL_SUCCESS or not count.value:
        return None
    platforms = (cl_platform_id * count.value)()
    if lib.clGetPlatformIDs(count.value, platforms, None) != CL_SUCCESS:
        return None

    # 先在所有平台找 GPU，再退回任意设备，避免先命中 CPU 平台。
    for device_type in (CL_DEVICE_TYPE_GPU, CL_DEVICE_TYPE_ALL):
        for platform in platforms:
            device_count = cl_uint()
            status = lib.clGetDeviceIDs(
                platform, device_type, 0, None, ctypes.byref(device_count)
            )
            if status != CL_SUCCESS or not device_count.value:
                continue
            devices = (cl_device_id * device_count.value)()
            if (
                lib.clGetDeviceIDs(
                    platform, device_type, device_count.value, devices, None
                )
                != CL_SUCCESS
            ):
                continue
            try:
                index = int(os.environ.get("MD5FP_OPENCL_DEVICE", "0"))
            except ValueError:
                index = 0
            if not 0 <= index < device_count.value:
                index = 0
            device = cl_device_id(devices[index])
            return {
                "lib": lib,
                "platform": platform,
                "device": device,
                "device_index": index,
                "platform_name": _info_string(
                    lib, lib.clGetPlatformInfo, platform, CL_PLATFORM_NAME
                ),
                "platform_version": _info_string(
                    lib, lib.clGetPlatformInfo, platform, CL_PLATFORM_VERSION
                ),
                "device_name": _info_string(
                    lib, lib.clGetDeviceInfo, device, CL_DEVICE_NAME
                ),
                "device_version": _info_string(
                    lib, lib.clGetDeviceInfo, device, CL_DEVICE_VERSION
                ),
            }
    return None


def opencl_available() -> bool:
    """当前环境是否有可用的 OpenCL 设备。"""
    return _select_device() is not None


class OpenCLBackend(Backend):
    """用 OpenCL 内核完成索引区间评分。"""

    name = "opencl"
    description = "OpenCL GPU 后端（index_scores：counter/splitmix + MD5 + 前缀比较）"
    device = "gpu"
    # 实测完整搜索约 0.85–1.0 G/s，远高于 CPU 原生后端。
    priority = 40
    supports_batch = False
    supports_index_scores = True
    supports_index_scores_compact = True
    preferred_batch_size = 1 << 24
    prefetch_batches = 16

    @classmethod
    def is_available(cls) -> bool:
        return opencl_available()

    def __init__(self) -> None:
        selected = _select_device()
        if selected is None:
            raise RuntimeError("没有可用的 OpenCL 设备；请检查 ICD 与驱动")

        self._lib = selected["lib"]
        self._platform = selected["platform"]
        self._device = selected["device"]
        self._device_name = selected["device_name"]
        self._platform_name = selected["platform_name"]
        self._device_version = selected["device_version"]
        self._lock = threading.Lock()
        self._reference = PythonBackend()

        err = cl_int()
        self._context = self._lib.clCreateContext(
            None, 1, ctypes.byref(self._device), None, None, ctypes.byref(err)
        )
        _check(self._lib, err.value, "clCreateContext")

        if hasattr(self._lib, "clCreateCommandQueueWithProperties"):
            self._queue = self._lib.clCreateCommandQueueWithProperties(
                self._context, self._device, None, ctypes.byref(err)
            )
        else:  # pragma: no cover - 老 loader
            self._queue = self._lib.clCreateCommandQueue(
                self._context, self._device, 0, ctypes.byref(err)
            )
        _check(self._lib, err.value, "clCreateCommandQueue")

        try:
            self._unroll = max(1, int(os.environ.get("MD5FP_OPENCL_UNROLL", "4")))
        except ValueError:
            self._unroll = 4
        try:
            self._local_size = max(1, int(os.environ.get("MD5FP_OPENCL_LOCAL", "64")))
        except ValueError:
            self._local_size = 64
        source = (
            f"#define UNROLL {self._unroll}\n"
            f"#define SCORE_LOCAL {self._local_size}\n"
            + _KERNEL_TEMPLATE
            + _REDUCE_KERNEL
        ).encode("utf-8")
        source_ptr = ctypes.c_char_p(source)
        source_len = ctypes.c_size_t(len(source))
        self._program = self._lib.clCreateProgramWithSource(
            self._context,
            1,
            ctypes.byref(source_ptr),
            ctypes.byref(source_len),
            ctypes.byref(err),
        )
        _check(self._lib, err.value, "clCreateProgramWithSource")

        build_status = self._lib.clBuildProgram(
            self._program, 1, ctypes.byref(self._device), b"-cl-std=CL1.2", None, None
        )
        if build_status != CL_SUCCESS:
            # 某些实现不接受 -cl-std；再用默认选项重试一次。
            build_status = self._lib.clBuildProgram(
                self._program, 1, ctypes.byref(self._device), None, None, None
            )
        if build_status != CL_SUCCESS:
            log = self._build_log()
            raise RuntimeError(
                f"OpenCL 内核编译失败（错误码 {build_status}）：\n{log}"
            )

        self._kernel = self._lib.clCreateKernel(
            self._program, b"md5fp_index_scores", ctypes.byref(err)
        )
        _check(self._lib, err.value, "clCreateKernel")
        self._reduce_kernel = self._lib.clCreateKernel(
            self._program, b"md5fp_max_u32", ctypes.byref(err)
        )
        _check(self._lib, err.value, "clCreateKernel(md5fp_max_u32)")

    def _build_log(self) -> str:
        size = ctypes.c_size_t()
        status = self._lib.clGetProgramBuildInfo(
            self._program,
            self._device,
            CL_PROGRAM_BUILD_LOG,
            0,
            None,
            ctypes.byref(size),
        )
        if status != CL_SUCCESS or not size.value:
            return ""
        buffer = ctypes.create_string_buffer(size.value)
        self._lib.clGetProgramBuildInfo(
            self._program,
            self._device,
            CL_PROGRAM_BUILD_LOG,
            size,
            buffer,
            None,
        )
        return buffer.value.decode("utf-8", "replace")

    def digest_hex(self, data: bytes) -> str:
        # 通用接口仍用标准库；GPU 热路径走 index_scores。
        return self._reference.digest_hex(data)

    def _prepare(self, start_index: int, count: int, mode: str):
        count = int(count)
        start_index = int(start_index)
        if count < 0:
            raise ValueError("count 不能为负")
        if start_index < 0 or start_index + count > _DOMAIN_SIZE:
            raise ValueError("索引区间超出定义域 [0, 2^128)")
        mode_id = {"counter": 0, "splitmix": 1}.get(mode)
        if mode_id is None:
            raise ValueError(f"未知枚举模式 {mode!r}（可选：counter、splitmix）")
        return count, start_index, mode_id

    def _groups_for(self, count: int) -> int:
        work_items = (count + self._unroll - 1) // self._unroll
        return (work_items + self._local_size - 1) // self._local_size

    def _enqueue_scores(
        self,
        buffer,
        group_max,
        start_index: int,
        count: int,
        mode_id: int,
        seed: int,
    ) -> None:
        self._set_arg_ulong(self._kernel, 1, (start_index >> 64) & _MASK64)
        self._set_arg_ulong(self._kernel, 2, start_index & _MASK64)
        self._set_arg_ulong(self._kernel, 3, seed & _MASK64)
        self._set_arg_uint(self._kernel, 4, mode_id)
        self._set_arg_ulong(self._kernel, 5, count)
        self._set_arg_mem(self._kernel, 0, buffer)
        self._set_arg_mem(self._kernel, 6, group_max)

        local = ctypes.c_size_t(self._local_size)
        global_size = ctypes.c_size_t(self._groups_for(count) * self._local_size)
        _check(
            self._lib,
            self._lib.clEnqueueNDRangeKernel(
                self._queue,
                self._kernel,
                1,
                None,
                ctypes.byref(global_size),
                ctypes.byref(local),
                0,
                None,
                None,
            ),
            "clEnqueueNDRangeKernel",
        )

    def index_scores(
        self, start_index: int, count: int, mode: str, seed: int = 0
    ) -> bytes:
        count, start_index, mode_id = self._prepare(start_index, count, mode)
        if count == 0:
            return b""

        out = (ctypes.c_ubyte * count)()
        groups = self._groups_for(count)
        err = cl_int()
        buffer = self._lib.clCreateBuffer(
            self._context,
            CL_MEM_WRITE_ONLY,
            ctypes.c_size_t(count),
            None,
            ctypes.byref(err),
        )
        _check(self._lib, err.value, "clCreateBuffer")
        group_buffer = self._lib.clCreateBuffer(
            self._context,
            CL_MEM_READ_WRITE,
            ctypes.c_size_t(groups * ctypes.sizeof(cl_uint)),
            None,
            ctypes.byref(err),
        )
        _check(self._lib, err.value, "clCreateBuffer(group_max)")
        try:
            with self._lock:
                self._enqueue_scores(
                    buffer, group_buffer, start_index, count, mode_id, seed
                )
                _check(
                    self._lib,
                    self._lib.clEnqueueReadBuffer(
                        self._queue,
                        buffer,
                        CL_TRUE,
                        0,
                        ctypes.c_size_t(count),
                        out,
                        0,
                        None,
                        None,
                    ),
                    "clEnqueueReadBuffer",
                )
                _check(self._lib, self._lib.clFinish(self._queue), "clFinish")
        finally:
            self._lib.clReleaseMemObject(group_buffer)
            self._lib.clReleaseMemObject(buffer)
        # bytes 与 list[int] 在 max/index/len/切片上行为一致，但转换在 C 层完成，
        # 1 MiB 批次约 1 ms；list(out) 会退化为逐元素 Python 构造（约 50 ms）。
        return bytes(out)

    def index_scores_compact(
        self,
        start_index: int,
        count: int,
        mode: str,
        seed: int = 0,
        target_k: int = 32,
    ) -> tuple[int, bytes | None]:
        """在 GPU 上求批内最大值；只有达到 target_k 才回传整批分数。"""
        count, start_index, mode_id = self._prepare(start_index, count, mode)
        if not 1 <= target_k <= 32:
            raise ValueError("target_k 必须在 1..32 之间")
        if count == 0:
            return 0, b""

        out = (ctypes.c_ubyte * count)()
        groups = self._groups_for(count)
        max_values = (cl_uint * _REDUCE_GROUPS)()
        err = cl_int()
        scores_buffer = self._lib.clCreateBuffer(
            self._context,
            CL_MEM_READ_WRITE,
            ctypes.c_size_t(count),
            None,
            ctypes.byref(err),
        )
        _check(self._lib, err.value, "clCreateBuffer")
        group_buffer = self._lib.clCreateBuffer(
            self._context,
            CL_MEM_READ_WRITE,
            ctypes.c_size_t(groups * ctypes.sizeof(cl_uint)),
            None,
            ctypes.byref(err),
        )
        _check(self._lib, err.value, "clCreateBuffer(group_max)")
        max_buffer = self._lib.clCreateBuffer(
            self._context,
            CL_MEM_READ_WRITE,
            ctypes.c_size_t(ctypes.sizeof(max_values)),
            None,
            ctypes.byref(err),
        )
        _check(self._lib, err.value, "clCreateBuffer(max)")
        try:
            with self._lock:
                self._enqueue_scores(
                    scores_buffer, group_buffer, start_index, count, mode_id, seed
                )

                self._set_arg_mem(self._reduce_kernel, 0, group_buffer)
                self._set_arg_ulong(self._reduce_kernel, 1, groups)
                self._set_arg_mem(self._reduce_kernel, 2, max_buffer)
                self._set_arg_uint(self._reduce_kernel, 3, 0)
                local = ctypes.c_size_t(_REDUCE_LOCAL)
                global_size = ctypes.c_size_t(_REDUCE_GROUPS * _REDUCE_LOCAL)
                _check(
                    self._lib,
                    self._lib.clEnqueueNDRangeKernel(
                        self._queue,
                        self._reduce_kernel,
                        1,
                        None,
                        ctypes.byref(global_size),
                        ctypes.byref(local),
                        0,
                        None,
                        None,
                    ),
                    "clEnqueueNDRangeKernel(max)",
                )
                _check(
                    self._lib,
                    self._lib.clEnqueueReadBuffer(
                        self._queue,
                        max_buffer,
                        CL_TRUE,
                        0,
                        ctypes.c_size_t(ctypes.sizeof(max_values)),
                        max_values,
                        0,
                        None,
                        None,
                    ),
                    "clEnqueueReadBuffer(max)",
                )
                batch_max = max(int(value) for value in max_values)
                if batch_max >= target_k:
                    _check(
                        self._lib,
                        self._lib.clEnqueueReadBuffer(
                            self._queue,
                            scores_buffer,
                            CL_TRUE,
                            0,
                            ctypes.c_size_t(count),
                            out,
                            0,
                            None,
                            None,
                        ),
                        "clEnqueueReadBuffer(scores)",
                    )
                _check(self._lib, self._lib.clFinish(self._queue), "clFinish")
        finally:
            self._lib.clReleaseMemObject(max_buffer)
            self._lib.clReleaseMemObject(group_buffer)
            self._lib.clReleaseMemObject(scores_buffer)

        if batch_max < target_k:
            return batch_max, None
        return batch_max, bytes(out)

    def index_scores_compact_many(
        self,
        start_index: int,
        count: int,
        batches: int,
        mode: str,
        seed: int = 0,
        target_k: int = 32,
    ) -> list[tuple[int, bytes | None]]:
        """一次提交 ``batches`` 个批次，最后统一读回各自的最大值。

        所有 score/reduce 内核先入队，主机只在最后阻塞一次；用于隐藏批间
        主机开销。命中批次才回传整批分数。
        """
        count, start_index, mode_id = self._prepare(start_index, count, mode)
        batches = int(batches)
        if batches < 1:
            raise ValueError("batches 必须为正")
        if not 1 <= target_k <= 32:
            raise ValueError("target_k 必须在 1..32 之间")
        if count == 0:
            return [(0, b"") for _ in range(batches)]
        if start_index + count * batches > _DOMAIN_SIZE:
            raise ValueError("索引区间超出定义域 [0, 2^128)")

        groups = self._groups_for(count)
        err = cl_int()
        max_values = (cl_uint * (_REDUCE_GROUPS * batches))()
        max_buffer = self._lib.clCreateBuffer(
            self._context,
            CL_MEM_READ_WRITE,
            ctypes.c_size_t(ctypes.sizeof(max_values)),
            None,
            ctypes.byref(err),
        )
        _check(self._lib, err.value, "clCreateBuffer(max)")
        buffers: list[tuple] = []
        try:
            with self._lock:
                for i in range(batches):
                    scores_buffer = self._lib.clCreateBuffer(
                        self._context,
                        CL_MEM_READ_WRITE,
                        ctypes.c_size_t(count),
                        None,
                        ctypes.byref(err),
                    )
                    _check(self._lib, err.value, "clCreateBuffer(scores)")
                    group_buffer = self._lib.clCreateBuffer(
                        self._context,
                        CL_MEM_READ_WRITE,
                        ctypes.c_size_t(groups * ctypes.sizeof(cl_uint)),
                        None,
                        ctypes.byref(err),
                    )
                    _check(self._lib, err.value, "clCreateBuffer(group_max)")
                    buffers.append((scores_buffer, group_buffer))
                    self._enqueue_scores(
                        scores_buffer,
                        group_buffer,
                        start_index + i * count,
                        count,
                        mode_id,
                        seed,
                    )
                    self._set_arg_mem(self._reduce_kernel, 0, group_buffer)
                    self._set_arg_ulong(self._reduce_kernel, 1, groups)
                    self._set_arg_mem(self._reduce_kernel, 2, max_buffer)
                    self._set_arg_uint(
                        self._reduce_kernel, 3, i * _REDUCE_GROUPS
                    )
                    local = ctypes.c_size_t(_REDUCE_LOCAL)
                    global_size = ctypes.c_size_t(
                        _REDUCE_GROUPS * _REDUCE_LOCAL
                    )
                    _check(
                        self._lib,
                        self._lib.clEnqueueNDRangeKernel(
                            self._queue,
                            self._reduce_kernel,
                            1,
                            None,
                            ctypes.byref(global_size),
                            ctypes.byref(local),
                            0,
                            None,
                            None,
                        ),
                        "clEnqueueNDRangeKernel(max)",
                    )

                _check(
                    self._lib,
                    self._lib.clEnqueueReadBuffer(
                        self._queue,
                        max_buffer,
                        CL_TRUE,
                        0,
                        ctypes.c_size_t(ctypes.sizeof(max_values)),
                        max_values,
                        0,
                        None,
                        None,
                    ),
                    "clEnqueueReadBuffer(max)",
                )

                results = []
                for i in range(batches):
                    offset = i * _REDUCE_GROUPS
                    batch_max = max(
                        int(max_values[offset + j])
                        for j in range(_REDUCE_GROUPS)
                    )
                    scores = None
                    if batch_max >= target_k:
                        out = (ctypes.c_ubyte * count)()
                        _check(
                            self._lib,
                            self._lib.clEnqueueReadBuffer(
                                self._queue,
                                buffers[i][0],
                                CL_TRUE,
                                0,
                                ctypes.c_size_t(count),
                                out,
                                0,
                                None,
                                None,
                            ),
                            "clEnqueueReadBuffer(scores)",
                        )
                        scores = bytes(out)
                    results.append((batch_max, scores))
                _check(self._lib, self._lib.clFinish(self._queue), "clFinish")
        finally:
            for scores_buffer, group_buffer in buffers:
                self._lib.clReleaseMemObject(group_buffer)
                self._lib.clReleaseMemObject(scores_buffer)
            self._lib.clReleaseMemObject(max_buffer)
        return results

    def _set_arg_ulong(self, kernel, index: int, value: int) -> None:
        argument = cl_ulong(value & _MASK64)
        _check(
            self._lib,
            self._lib.clSetKernelArg(
                kernel, index, ctypes.sizeof(argument), ctypes.byref(argument)
            ),
            f"clSetKernelArg({index})",
        )

    def _set_arg_uint(self, kernel, index: int, value: int) -> None:
        argument = cl_uint(value)
        _check(
            self._lib,
            self._lib.clSetKernelArg(
                kernel, index, ctypes.sizeof(argument), ctypes.byref(argument)
            ),
            f"clSetKernelArg({index})",
        )

    def _set_arg_mem(self, kernel, index: int, value: cl_mem) -> None:
        argument = cl_mem(value)
        _check(
            self._lib,
            self._lib.clSetKernelArg(
                kernel, index, ctypes.sizeof(argument), ctypes.byref(argument)
            ),
            f"clSetKernelArg({index})",
        )

    def info(self) -> dict:
        payload = super().info()
        payload.update(
            {
                "opencl_platform": self._platform_name,
                "opencl_device": self._device_name,
                "opencl_version": self._device_version,
            }
        )
        return payload
