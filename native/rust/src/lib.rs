//! 便携式 MD5 标量实现（Rust，无第三方 crate）。
//!
//! 导出与 C 版本相同的 C ABI：
//! `md5fp_md5_hex(data, len, out[33])`。

use std::os::raw::{c_char, c_uchar};

const T: [u32; 64] = [
    0xd76aa478, 0xe8c7b756, 0x242070db, 0xc1bdceee,
    0xf57c0faf, 0x4787c62a, 0xa8304613, 0xfd469501,
    0x698098d8, 0x8b44f7af, 0xffff5bb1, 0x895cd7be,
    0x6b901122, 0xfd987193, 0xa679438e, 0x49b40821,
    0xf61e2562, 0xc040b340, 0x265e5a51, 0xe9b6c7aa,
    0xd62f105d, 0x02441453, 0xd8a1e681, 0xe7d3fbc8,
    0x21e1cde6, 0xc33707d6, 0xf4d50d87, 0x455a14ed,
    0xa9e3e905, 0xfcefa3f8, 0x676f02d9, 0x8d2a4c8a,
    0xfffa3942, 0x8771f681, 0x6d9d6122, 0xfde5380c,
    0xa4beea44, 0x4bdecfa9, 0xf6bb4b60, 0xbebfbc70,
    0x289b7ec6, 0xeaa127fa, 0xd4ef3085, 0x04881d05,
    0xd9d4d039, 0xe6db99e5, 0x1fa27cf8, 0xc4ac5665,
    0xf4292244, 0x432aff97, 0xab9423a7, 0xfc93a039,
    0x655b59c3, 0x8f0ccc92, 0xffeff47d, 0x85845dd1,
    0x6fa87e4f, 0xfe2ce6e0, 0xa3014314, 0x4e0811a1,
    0xf7537e82, 0xbd3af235, 0x2ad7d2bb, 0xeb86d391,
];

const S: [u32; 64] = [
    7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22,
    5, 9, 14, 20, 5, 9, 14, 20, 5, 9, 14, 20, 5, 9, 14, 20,
    4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23,
    6, 10, 15, 21, 6, 10, 15, 21, 6, 10, 15, 21, 6, 10, 15, 21,
];

#[inline]
fn rotl(x: u32, n: u32) -> u32 {
    x.rotate_left(n)
}

fn transform(state: &mut [u32; 4], block: &[u8]) {
    let mut m = [0u32; 16];
    for (i, slot) in m.iter_mut().enumerate() {
        *slot = u32::from_le_bytes([
            block[i * 4],
            block[i * 4 + 1],
            block[i * 4 + 2],
            block[i * 4 + 3],
        ]);
    }

    let (mut a, mut b, mut c, mut d) = (state[0], state[1], state[2], state[3]);

    for i in 0..64 {
        let (f, g) = if i < 16 {
            ((b & c) | (!b & d), i)
        } else if i < 32 {
            ((d & b) | (!d & c), (5 * i + 1) & 15)
        } else if i < 48 {
            (b ^ c ^ d, (3 * i + 5) & 15)
        } else {
            (c ^ (b | !d), (7 * i) & 15)
        };

        let tmp = a
            .wrapping_add(f)
            .wrapping_add(T[i])
            .wrapping_add(m[g]);
        a = d;
        d = c;
        c = b;
        b = b.wrapping_add(rotl(tmp, S[i]));
    }

    state[0] = state[0].wrapping_add(a);
    state[1] = state[1].wrapping_add(b);
    state[2] = state[2].wrapping_add(c);
    state[3] = state[3].wrapping_add(d);
}

fn md5(data: &[u8]) -> [u8; 16] {
    let mut state = [0x67452301u32, 0xefcdab89u32, 0x98badcfeu32, 0x10325476u32];

    let mut chunks = data.chunks_exact(64);
    for block in chunks.by_ref() {
        transform(&mut state, block);
    }
    let rem = chunks.remainder();

    let mut tail = [0u8; 128];
    tail[..rem.len()].copy_from_slice(rem);
    tail[rem.len()] = 0x80;

    let pad_len = if rem.len() < 56 { 64 } else { 128 };
    let bits = (data.len() as u64).wrapping_mul(8);
    tail[pad_len - 8..pad_len].copy_from_slice(&bits.to_le_bytes());

    transform(&mut state, &tail[..64]);
    if pad_len == 128 {
        transform(&mut state, &tail[64..128]);
    }

    let mut out = [0u8; 16];
    for i in 0..4 {
        out[i * 4..i * 4 + 4].copy_from_slice(&state[i].to_le_bytes());
    }
    out
}

#[no_mangle]
pub unsafe extern "C" fn md5fp_md5(data: *const c_uchar, len: usize, out: *mut c_uchar) {
    let input: &[u8] = if len == 0 {
        &[]
    } else {
        std::slice::from_raw_parts(data, len)
    };
    let digest = md5(input);
    std::ptr::copy_nonoverlapping(digest.as_ptr(), out, 16);
}

fn md5_hex_raw(input: &[u8], out: &mut [u8]) {
    let digest = md5(input);
    const HEX: &[u8; 16] = b"0123456789abcdef";
    for i in 0..16 {
        out[i * 2] = HEX[(digest[i] >> 4) as usize];
        out[i * 2 + 1] = HEX[(digest[i] & 0x0f) as usize];
    }
}

#[no_mangle]
pub unsafe extern "C" fn md5fp_md5_hex(data: *const c_uchar, len: usize, out: *mut c_char) {
    let input: &[u8] = if len == 0 {
        &[]
    } else {
        std::slice::from_raw_parts(data, len)
    };
    let out_slice = std::slice::from_raw_parts_mut(out as *mut u8, 33);
    md5_hex_raw(input, &mut out_slice[..32]);
    out_slice[32] = 0;
}

#[no_mangle]
pub unsafe extern "C" fn md5fp_md5_hex_batch(
    data: *const c_uchar,
    count: usize,
    stride: usize,
    out: *mut c_char,
) {
    let out_slice = std::slice::from_raw_parts_mut(out as *mut u8, count * 32);
    for i in 0..count {
        let input: &[u8] = if stride == 0 {
            &[]
        } else {
            std::slice::from_raw_parts(data.add(i * stride), stride)
        };
        md5_hex_raw(input, &mut out_slice[i * 32..(i + 1) * 32]);
    }
}

fn prefix_score(input: &[u8], digest: &[u8; 16]) -> u8 {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let limit = input.len().min(32);
    for i in 0..limit {
        let byte = digest[i / 2];
        let ch = if i % 2 == 0 {
            HEX[(byte >> 4) as usize]
        } else {
            HEX[(byte & 0x0f) as usize]
        };
        if input[i] != ch {
            return i as u8;
        }
    }
    limit as u8
}

#[no_mangle]
pub unsafe extern "C" fn md5fp_scores_batch(
    data: *const c_uchar,
    count: usize,
    stride: usize,
    out: *mut c_uchar,
) {
    let out_slice = std::slice::from_raw_parts_mut(out, count);
    for i in 0..count {
        let input: &[u8] = if stride == 0 {
            &[]
        } else {
            std::slice::from_raw_parts(data.add(i * stride), stride)
        };
        let digest = md5(input);
        out_slice[i] = prefix_score(input, &digest);
    }
}

#[inline]
fn splitmix64(x: u64) -> u64 {
    let x = x.wrapping_add(0x9E3779B97F4A7C15);
    let mut z = x;
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58476D1CE4E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D049BB133111EB);
    z ^ (z >> 31)
}

fn to_hex_128(value: u128, out: &mut [u8; 32]) {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    for i in 0..32 {
        let shift = 124 - 4 * (i as u32);
        out[i] = HEX[((value >> shift) & 0x0f) as usize];
    }
}

#[no_mangle]
pub unsafe extern "C" fn md5fp_index_scores_batch(
    start_hi: u64,
    start_lo: u64,
    seed: u64,
    mode: u32,
    count: usize,
    out: *mut c_uchar,
) {
    let start = ((start_hi as u128) << 64) | start_lo as u128;
    let out_slice = std::slice::from_raw_parts_mut(out, count);
    for i in 0..count {
        let index = start.wrapping_add(i as u128);
        let value = if mode == 1 {
            let hi = ((index >> 64) as u64) ^ seed;
            let lo = index as u64;
            ((splitmix64(hi) as u128) << 64) | splitmix64(lo) as u128
        } else {
            index
        };
        let mut text = [0u8; 32];
        to_hex_128(value, &mut text);
        let digest = md5(&text);
        out_slice[i] = prefix_score(&text, &digest);
    }
}
