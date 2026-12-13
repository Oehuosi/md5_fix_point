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

fn candidate_text(hi: u64, lo: u64, seed: u64, mode: u32) -> [u8; 32] {
    let value = if mode == 1 {
        let h = hi ^ seed;
        ((splitmix64(h) as u128) << 64) | splitmix64(lo) as u128
    } else {
        ((hi as u128) << 64) | lo as u128
    };
    let mut text = [0u8; 32];
    to_hex_128(value, &mut text);
    text
}

fn build_block_words(text: &[u8; 32]) -> [u32; 16] {
    let mut m = [0u32; 16];
    for i in 0..8 {
        m[i] = u32::from_le_bytes([
            text[i * 4],
            text[i * 4 + 1],
            text[i * 4 + 2],
            text[i * 4 + 3],
        ]);
    }
    m[8] = 0x00000080;
    m[14] = 256; // 32 字节 = 256 bit
    m
}

fn state_to_bytes(a: u32, b: u32, c: u32, d: u32) -> [u8; 16] {
    let mut out = [0u8; 16];
    out[0..4].copy_from_slice(&a.to_le_bytes());
    out[4..8].copy_from_slice(&b.to_le_bytes());
    out[8..12].copy_from_slice(&c.to_le_bytes());
    out[12..16].copy_from_slice(&d.to_le_bytes());
    out
}

fn index_scores_scalar(
    start_hi: u64,
    start_lo: u64,
    seed: u64,
    mode: u32,
    count: usize,
    out: &mut [u8],
) {
    let mut index = ((start_hi as u128) << 64) | start_lo as u128;
    for i in 0..count {
        let text = candidate_text((index >> 64) as u64, index as u64, seed, mode);
        let digest = md5(&text);
        out[i] = prefix_score(&text, &digest);
        index = index.wrapping_add(1);
    }
}

const MB: usize = 8;

#[inline(always)]
fn transform_multi(
    a: &mut [u32; MB],
    b: &mut [u32; MB],
    c: &mut [u32; MB],
    d: &mut [u32; MB],
    messages: &[[u32; 16]; MB],
) {
    let ia = *a;
    let ib = *b;
    let ic = *c;
    let id = *d;

    for step in 0..64 {
        let t = T[step];
        let s = S[step];
        let (g, round) = if step < 16 {
            (step, 0)
        } else if step < 32 {
            ((5 * step + 1) & 15, 1)
        } else if step < 48 {
            ((3 * step + 5) & 15, 2)
        } else {
            ((7 * step) & 15, 3)
        };

        for k in 0..MB {
            unsafe {
                let mut av = *a.get_unchecked(k);
                let mut bv = *b.get_unchecked(k);
                let mut cv = *c.get_unchecked(k);
                let mut dv = *d.get_unchecked(k);

                let f = match round {
                    0 => (bv & cv) | (!bv & dv),
                    1 => (dv & bv) | (!dv & cv),
                    2 => bv ^ cv ^ dv,
                    _ => cv ^ (bv | !dv),
                };
                let msg = *messages.get_unchecked(k).get_unchecked(g);
                let tmp = av.wrapping_add(f).wrapping_add(t).wrapping_add(msg);
                av = dv;
                dv = cv;
                cv = bv;
                bv = bv.wrapping_add(rotl(tmp, s));

                *a.get_unchecked_mut(k) = av;
                *b.get_unchecked_mut(k) = bv;
                *c.get_unchecked_mut(k) = cv;
                *d.get_unchecked_mut(k) = dv;
            }
        }
    }

    for k in 0..MB {
        unsafe {
            let av = a.get_unchecked(k).wrapping_add(*ia.get_unchecked(k));
            let bv = b.get_unchecked(k).wrapping_add(*ib.get_unchecked(k));
            let cv = c.get_unchecked(k).wrapping_add(*ic.get_unchecked(k));
            let dv = d.get_unchecked(k).wrapping_add(*id.get_unchecked(k));
            *a.get_unchecked_mut(k) = av;
            *b.get_unchecked_mut(k) = bv;
            *c.get_unchecked_mut(k) = cv;
            *d.get_unchecked_mut(k) = dv;
        }
    }
}

fn index_scores_multi(
    start_hi: u64,
    start_lo: u64,
    seed: u64,
    mode: u32,
    count: usize,
    out: &mut [u8],
) {
    let mut index = ((start_hi as u128) << 64) | start_lo as u128;
    let mut i = 0;
    while i + MB <= count {
        let mut texts = [[0u8; 32]; MB];
        let mut messages = [[0u32; 16]; MB];
        let mut a = [0u32; MB];
        let mut b = [0u32; MB];
        let mut c = [0u32; MB];
        let mut d = [0u32; MB];
        for k in 0..MB {
            let text = candidate_text((index >> 64) as u64, index as u64, seed, mode);
            texts[k] = text;
            messages[k] = build_block_words(&text);
            a[k] = 0x67452301;
            b[k] = 0xefcdab89;
            c[k] = 0x98badcfe;
            d[k] = 0x10325476;
            index = index.wrapping_add(1);
        }
        transform_multi(&mut a, &mut b, &mut c, &mut d, &messages);
        for k in 0..MB {
            let digest = state_to_bytes(a[k], b[k], c[k], d[k]);
            out[i + k] = prefix_score(&texts[k], &digest);
        }
        i += MB;
    }
    if i < count {
        index_scores_scalar(
            (index >> 64) as u64,
            index as u64,
            seed,
            mode,
            count - i,
            &mut out[i..],
        );
    }
}

#[cfg(target_arch = "x86_64")]
mod avx2 {
    use super::*;
    use std::arch::x86_64::*;

    #[inline(always)]
    unsafe fn rotl256(x: __m256i, n: i32) -> __m256i {
        let left = _mm256_sllv_epi32(x, _mm256_set1_epi32(n));
        let right = _mm256_srlv_epi32(x, _mm256_set1_epi32(32 - n));
        _mm256_or_si256(left, right)
    }

    #[target_feature(enable = "avx2")]
    pub unsafe fn index_scores_avx2(
        start_hi: u64,
        start_lo: u64,
        seed: u64,
        mode: u32,
        count: usize,
        out: &mut [u8],
    ) {
        let mut index = ((start_hi as u128) << 64) | start_lo as u128;
        let mut i = 0;
        while i + 8 <= count {
            let mut texts = [[0u8; 32]; 8];
            let mut w = [[0u32; 8]; 8];
            for k in 0..8 {
                let text = candidate_text((index >> 64) as u64, index as u64, seed, mode);
                texts[k] = text;
                for j in 0..8 {
                    w[k][j] = u32::from_le_bytes([
                        text[j * 4],
                        text[j * 4 + 1],
                        text[j * 4 + 2],
                        text[j * 4 + 3],
                    ]);
                }
                index = index.wrapping_add(1);
            }

            let mut m = [_mm256_setzero_si256(); 16];
            for j in 0..8 {
                m[j] = _mm256_setr_epi32(
                    w[0][j] as i32,
                    w[1][j] as i32,
                    w[2][j] as i32,
                    w[3][j] as i32,
                    w[4][j] as i32,
                    w[5][j] as i32,
                    w[6][j] as i32,
                    w[7][j] as i32,
                );
            }
            m[8] = _mm256_set1_epi32(0x80);
            for slot in m.iter_mut().skip(9).take(5) {
                *slot = _mm256_setzero_si256();
            }
            m[14] = _mm256_set1_epi32(256);
            m[15] = _mm256_setzero_si256();

            let mut a = _mm256_set1_epi32(0x67452301u32 as i32);
            let mut b = _mm256_set1_epi32(0xefcdab89u32 as i32);
            let mut c = _mm256_set1_epi32(0x98badcfeu32 as i32);
            let mut d = _mm256_set1_epi32(0x10325476u32 as i32);
            let a0 = a;
            let b0 = b;
            let c0 = c;
            let d0 = d;

            for step in 0..64 {
                let (f, g) = if step < 16 {
                    (
                        _mm256_or_si256(
                            _mm256_and_si256(b, c),
                            _mm256_andnot_si256(b, d),
                        ),
                        step,
                    )
                } else if step < 32 {
                    (
                        _mm256_or_si256(
                            _mm256_and_si256(d, b),
                            _mm256_andnot_si256(d, c),
                        ),
                        (5 * step + 1) & 15,
                    )
                } else if step < 48 {
                    (
                        _mm256_xor_si256(_mm256_xor_si256(b, c), d),
                        (3 * step + 5) & 15,
                    )
                } else {
                    let not_d = _mm256_xor_si256(d, _mm256_set1_epi32(-1));
                    (
                        _mm256_xor_si256(c, _mm256_or_si256(b, not_d)),
                        (7 * step) & 15,
                    )
                };

                let tmp = _mm256_add_epi32(
                    _mm256_add_epi32(a, f),
                    _mm256_add_epi32(_mm256_set1_epi32(T[step] as i32), m[g]),
                );
                a = d;
                d = c;
                c = b;
                b = _mm256_add_epi32(b, rotl256(tmp, S[step] as i32));
            }

            a = _mm256_add_epi32(a, a0);
            b = _mm256_add_epi32(b, b0);
            c = _mm256_add_epi32(c, c0);
            d = _mm256_add_epi32(d, d0);

            let mut sa = [0u32; 8];
            let mut sb = [0u32; 8];
            let mut sc = [0u32; 8];
            let mut sd = [0u32; 8];
            _mm256_storeu_si256(sa.as_mut_ptr() as *mut __m256i, a);
            _mm256_storeu_si256(sb.as_mut_ptr() as *mut __m256i, b);
            _mm256_storeu_si256(sc.as_mut_ptr() as *mut __m256i, c);
            _mm256_storeu_si256(sd.as_mut_ptr() as *mut __m256i, d);

            for k in 0..8 {
                let digest = state_to_bytes(sa[k], sb[k], sc[k], sd[k]);
                out[i + k] = prefix_score(&texts[k], &digest);
            }
            i += 8;
        }

        if i < count {
            index_scores_scalar(
                (index >> 64) as u64,
                index as u64,
                seed,
                mode,
                count - i,
                &mut out[i..],
            );
        }
    }
}

#[cfg(target_arch = "x86_64")]
mod avx512 {
    use super::*;
    use std::arch::x86_64::*;

    #[inline(always)]
    unsafe fn rotl512(x: __m512i, n: i32) -> __m512i {
        let left = _mm512_sllv_epi32(x, _mm512_set1_epi32(n));
        let right = _mm512_srlv_epi32(x, _mm512_set1_epi32(32 - n));
        _mm512_or_si512(left, right)
    }

    #[target_feature(enable = "avx512f")]
    pub unsafe fn index_scores_avx512(
        start_hi: u64,
        start_lo: u64,
        seed: u64,
        mode: u32,
        count: usize,
        out: &mut [u8],
    ) {
        let mut index = ((start_hi as u128) << 64) | start_lo as u128;
        let mut i = 0;
        while i + 16 <= count {
            let mut texts = [[0u8; 32]; 16];
            let mut w = [[0u32; 8]; 16];
            for k in 0..16 {
                let text = candidate_text((index >> 64) as u64, index as u64, seed, mode);
                texts[k] = text;
                for j in 0..8 {
                    w[k][j] = u32::from_le_bytes([
                        text[j * 4],
                        text[j * 4 + 1],
                        text[j * 4 + 2],
                        text[j * 4 + 3],
                    ]);
                }
                index = index.wrapping_add(1);
            }

            let mut m = [_mm512_setzero_si512(); 16];
            for j in 0..8 {
                m[j] = _mm512_setr_epi32(
                    w[0][j] as i32,
                    w[1][j] as i32,
                    w[2][j] as i32,
                    w[3][j] as i32,
                    w[4][j] as i32,
                    w[5][j] as i32,
                    w[6][j] as i32,
                    w[7][j] as i32,
                    w[8][j] as i32,
                    w[9][j] as i32,
                    w[10][j] as i32,
                    w[11][j] as i32,
                    w[12][j] as i32,
                    w[13][j] as i32,
                    w[14][j] as i32,
                    w[15][j] as i32,
                );
            }
            m[8] = _mm512_set1_epi32(0x80);
            for slot in m.iter_mut().skip(9).take(5) {
                *slot = _mm512_setzero_si512();
            }
            m[14] = _mm512_set1_epi32(256);
            m[15] = _mm512_setzero_si512();

            let mut a = _mm512_set1_epi32(0x67452301u32 as i32);
            let mut b = _mm512_set1_epi32(0xefcdab89u32 as i32);
            let mut c = _mm512_set1_epi32(0x98badcfeu32 as i32);
            let mut d = _mm512_set1_epi32(0x10325476u32 as i32);
            let a0 = a;
            let b0 = b;
            let c0 = c;
            let d0 = d;

            for step in 0..64 {
                let (f, g) = if step < 16 {
                    (
                        _mm512_or_si512(
                            _mm512_and_si512(b, c),
                            _mm512_andnot_si512(b, d),
                        ),
                        step,
                    )
                } else if step < 32 {
                    (
                        _mm512_or_si512(
                            _mm512_and_si512(d, b),
                            _mm512_andnot_si512(d, c),
                        ),
                        (5 * step + 1) & 15,
                    )
                } else if step < 48 {
                    (
                        _mm512_xor_si512(_mm512_xor_si512(b, c), d),
                        (3 * step + 5) & 15,
                    )
                } else {
                    let not_d = _mm512_xor_si512(d, _mm512_set1_epi32(-1));
                    (
                        _mm512_xor_si512(c, _mm512_or_si512(b, not_d)),
                        (7 * step) & 15,
                    )
                };

                let tmp = _mm512_add_epi32(
                    _mm512_add_epi32(a, f),
                    _mm512_add_epi32(_mm512_set1_epi32(T[step] as i32), m[g]),
                );
                a = d;
                d = c;
                c = b;
                b = _mm512_add_epi32(b, rotl512(tmp, S[step] as i32));
            }

            a = _mm512_add_epi32(a, a0);
            b = _mm512_add_epi32(b, b0);
            c = _mm512_add_epi32(c, c0);
            d = _mm512_add_epi32(d, d0);

            let mut sa = [0u32; 16];
            let mut sb = [0u32; 16];
            let mut sc = [0u32; 16];
            let mut sd = [0u32; 16];
            _mm512_storeu_si512(sa.as_mut_ptr() as *mut _, a);
            _mm512_storeu_si512(sb.as_mut_ptr() as *mut _, b);
            _mm512_storeu_si512(sc.as_mut_ptr() as *mut _, c);
            _mm512_storeu_si512(sd.as_mut_ptr() as *mut _, d);

            for k in 0..16 {
                let digest = state_to_bytes(sa[k], sb[k], sc[k], sd[k]);
                out[i + k] = prefix_score(&texts[k], &digest);
            }
            i += 16;
        }

        if i < count {
            index_scores_multi(
                (index >> 64) as u64,
                index as u64,
                seed,
                mode,
                count - i,
                &mut out[i..],
            );
        }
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
    if count == 0 {
        return;
    }
    let out_slice = std::slice::from_raw_parts_mut(out, count);
    let impl_name = std::env::var("MD5FP_IMPL").unwrap_or_default();
    let force_scalar = impl_name == "scalar";
    let force_multi = impl_name == "multibuffer";
    let force_avx2 = impl_name == "avx2";

    #[cfg(target_arch = "x86_64")]
    {
        if !force_scalar && !force_multi {
            let avx512_ok = std::is_x86_feature_detected!("avx512f");
            let avx2_ok = std::is_x86_feature_detected!("avx2");
            if !force_avx2 && avx512_ok {
                avx512::index_scores_avx512(
                    start_hi,
                    start_lo,
                    seed,
                    mode,
                    count,
                    &mut out_slice[..],
                );
                return;
            }
            if avx2_ok {
                avx2::index_scores_avx2(
                    start_hi,
                    start_lo,
                    seed,
                    mode,
                    count,
                    &mut out_slice[..],
                );
                return;
            }
        }
    }

    if force_scalar || count < MB {
        index_scores_scalar(start_hi, start_lo, seed, mode, count, out_slice);
    } else {
        index_scores_multi(start_hi, start_lo, seed, mode, count, out_slice);
    }
}

#[no_mangle]
pub extern "C" fn md5fp_has_avx2() -> i32 {
    #[cfg(target_arch = "x86_64")]
    {
        return if std::is_x86_feature_detected!("avx2") {
            1
        } else {
            0
        };
    }
    #[cfg(not(target_arch = "x86_64"))]
    {
        0
    }
}

#[no_mangle]
pub extern "C" fn md5fp_has_avx512() -> i32 {
    #[cfg(target_arch = "x86_64")]
    {
        return if std::is_x86_feature_detected!("avx512f") {
            1
        } else {
            0
        };
    }
    #[cfg(not(target_arch = "x86_64"))]
    {
        0
    }
}
