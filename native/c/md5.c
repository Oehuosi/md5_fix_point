/* 便携式 MD5 标量实现（C99；也可被 C++ 编译器编译）。
 * 无第三方依赖；用于 md5fp 的 C/C++ 标量后端。
 */
#include "md5.h"

#include <stdlib.h>
#include <string.h>

#if defined(__x86_64__) || defined(__i386__)
#include <immintrin.h>
#define MD5FP_X86 1
#else
#define MD5FP_X86 0
#endif

static const uint32_t T[64] = {
    0xd76aa478u, 0xe8c7b756u, 0x242070dbu, 0xc1bdceeeu,
    0xf57c0fafu, 0x4787c62au, 0xa8304613u, 0xfd469501u,
    0x698098d8u, 0x8b44f7afu, 0xffff5bb1u, 0x895cd7beu,
    0x6b901122u, 0xfd987193u, 0xa679438eu, 0x49b40821u,
    0xf61e2562u, 0xc040b340u, 0x265e5a51u, 0xe9b6c7aau,
    0xd62f105du, 0x02441453u, 0xd8a1e681u, 0xe7d3fbc8u,
    0x21e1cde6u, 0xc33707d6u, 0xf4d50d87u, 0x455a14edu,
    0xa9e3e905u, 0xfcefa3f8u, 0x676f02d9u, 0x8d2a4c8au,
    0xfffa3942u, 0x8771f681u, 0x6d9d6122u, 0xfde5380cu,
    0xa4beea44u, 0x4bdecfa9u, 0xf6bb4b60u, 0xbebfbc70u,
    0x289b7ec6u, 0xeaa127fau, 0xd4ef3085u, 0x04881d05u,
    0xd9d4d039u, 0xe6db99e5u, 0x1fa27cf8u, 0xc4ac5665u,
    0xf4292244u, 0x432aff97u, 0xab9423a7u, 0xfc93a039u,
    0x655b59c3u, 0x8f0ccc92u, 0xffeff47du, 0x85845dd1u,
    0x6fa87e4fu, 0xfe2ce6e0u, 0xa3014314u, 0x4e0811a1u,
    0xf7537e82u, 0xbd3af235u, 0x2ad7d2bbu, 0xeb86d391u,
};

static const uint32_t S[64] = {
    7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22,
    5, 9, 14, 20, 5, 9, 14, 20, 5, 9, 14, 20, 5, 9, 14, 20,
    4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23,
    6, 10, 15, 21, 6, 10, 15, 21, 6, 10, 15, 21, 6, 10, 15, 21,
};

static uint32_t rotl32(uint32_t x, uint32_t n) {
    return (x << n) | (x >> (32 - n));
}

static void md5_transform_words(uint32_t state[4], const uint32_t M[16]) {
    uint32_t a = state[0];
    uint32_t b = state[1];
    uint32_t c = state[2];
    uint32_t d = state[3];

    for (int i = 0; i < 64; i++) {
        uint32_t f;
        int g;
        if (i < 16) {
            f = (b & c) | (~b & d);
            g = i;
        } else if (i < 32) {
            f = (d & b) | (~d & c);
            g = (5 * i + 1) & 15;
        } else if (i < 48) {
            f = b ^ c ^ d;
            g = (3 * i + 5) & 15;
        } else {
            f = c ^ (b | ~d);
            g = (7 * i) & 15;
        }
        f = f + a + T[i] + M[g];
        a = d;
        d = c;
        c = b;
        b = b + rotl32(f, S[i]);
    }

    state[0] += a;
    state[1] += b;
    state[2] += c;
    state[3] += d;
}

static void md5_transform(uint32_t state[4], const uint8_t block[64]) {
    uint32_t M[16];
    for (int i = 0; i < 16; i++) {
        M[i] = (uint32_t)block[i * 4]
             | ((uint32_t)block[i * 4 + 1] << 8)
             | ((uint32_t)block[i * 4 + 2] << 16)
             | ((uint32_t)block[i * 4 + 3] << 24);
    }
    md5_transform_words(state, M);
}

void md5fp_md5(const uint8_t *data, size_t len, uint8_t out[16]) {
    uint32_t state[4] = {0x67452301u, 0xefcdab89u, 0x98badcfeu, 0x10325476u};

    size_t full = len / 64;
    for (size_t i = 0; i < full; i++) {
        md5_transform(state, data + i * 64);
    }

    uint8_t tail[128];
    size_t rem = len - full * 64;
    if (rem) {
        memcpy(tail, data + full * 64, rem);
    }
    tail[rem] = 0x80;

    size_t pad_len = (rem < 56) ? 64 : 128;
    memset(tail + rem + 1, 0, pad_len - rem - 1 - 8);

    uint64_t bits = (uint64_t)len * 8u;
    for (int i = 0; i < 8; i++) {
        tail[pad_len - 8 + (size_t)i] = (uint8_t)(bits >> (8 * i));
    }

    md5_transform(state, tail);
    if (pad_len == 128) {
        md5_transform(state, tail + 64);
    }

    for (int i = 0; i < 4; i++) {
        out[i * 4] = (uint8_t)(state[i] & 0xffu);
        out[i * 4 + 1] = (uint8_t)((state[i] >> 8) & 0xffu);
        out[i * 4 + 2] = (uint8_t)((state[i] >> 16) & 0xffu);
        out[i * 4 + 3] = (uint8_t)((state[i] >> 24) & 0xffu);
    }
}

static void md5_hex_raw(const uint8_t *data, size_t len, char out[32]) {
    static const char hex[] = "0123456789abcdef";
    uint8_t digest[16];
    md5fp_md5(data, len, digest);
    for (int i = 0; i < 16; i++) {
        out[i * 2] = hex[digest[i] >> 4];
        out[i * 2 + 1] = hex[digest[i] & 0x0fu];
    }
}

void md5fp_md5_hex(const uint8_t *data, size_t len, char out[33]) {
    md5_hex_raw(data, len, out);
    out[32] = '\0';
}

void md5fp_md5_hex_batch(const uint8_t *data, size_t count, size_t stride, char *out) {
    for (size_t i = 0; i < count; i++) {
        md5_hex_raw(data + i * stride, stride, out + i * 32);
    }
}

static uint8_t prefix_score(const uint8_t *input, size_t len, const uint8_t digest[16]) {
    static const char hex[] = "0123456789abcdef";
    size_t limit = len < 32 ? len : 32;
    for (size_t i = 0; i < limit; i++) {
        uint8_t byte = digest[i / 2];
        char ch = (i % 2 == 0) ? hex[byte >> 4] : hex[byte & 0x0fu];
        if (input[i] != (uint8_t)ch) {
            return (uint8_t)i;
        }
    }
    return (uint8_t)limit;
}

void md5fp_scores_batch(const uint8_t *data, size_t count, size_t stride, uint8_t *out) {
    for (size_t i = 0; i < count; i++) {
        const uint8_t *input = data + i * stride;
        uint8_t digest[16];
        md5fp_md5(input, stride, digest);
        out[i] = prefix_score(input, stride, digest);
    }
}

static uint64_t splitmix64(uint64_t x) {
    x += 0x9E3779B97F4A7C15ULL;
    uint64_t z = x;
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
    return z ^ (z >> 31);
}

static void to_hex_128(uint64_t hi, uint64_t lo, char out[32]) {
    static const char hex[] = "0123456789abcdef";
    for (int i = 0; i < 16; i++) {
        unsigned shift = (unsigned)(60 - 4 * i);
        out[i] = hex[(hi >> shift) & 0x0fu];
        out[16 + i] = hex[(lo >> shift) & 0x0fu];
    }
}

static void candidate_text(uint64_t hi, uint64_t lo, uint64_t seed, uint32_t mode,
                           char out[32]) {
    uint64_t value_hi = hi;
    uint64_t value_lo = lo;
    if (mode == 1) {
        value_hi = splitmix64(hi ^ seed);
        value_lo = splitmix64(lo);
    }
    to_hex_128(value_hi, value_lo, out);
}

static void state_to_bytes(uint32_t a, uint32_t b, uint32_t c, uint32_t d,
                           uint8_t out[16]) {
    uint32_t states[4] = {a, b, c, d};
    for (int i = 0; i < 4; i++) {
        out[i * 4] = (uint8_t)(states[i] & 0xffu);
        out[i * 4 + 1] = (uint8_t)((states[i] >> 8) & 0xffu);
        out[i * 4 + 2] = (uint8_t)((states[i] >> 16) & 0xffu);
        out[i * 4 + 3] = (uint8_t)((states[i] >> 24) & 0xffu);
    }
}

static void index_scores_scalar(uint64_t start_hi, uint64_t start_lo, uint64_t seed,
                                uint32_t mode, size_t count, uint8_t *out) {
    uint64_t hi = start_hi;
    uint64_t lo = start_lo;
    for (size_t i = 0; i < count; i++) {
        char text[32];
        candidate_text(hi, lo, seed, mode, text);

        uint8_t digest[16];
        md5fp_md5((const uint8_t *)text, 32, digest);
        out[i] = prefix_score((const uint8_t *)text, 32, digest);

        if (++lo == 0) {
            ++hi;
        }
    }
}

#define MD5_MB 8

static void build_block_words(const char text[32], uint32_t M[16]) {
    for (int i = 0; i < 8; i++) {
        M[i] = (uint32_t)(uint8_t)text[i * 4]
             | ((uint32_t)(uint8_t)text[i * 4 + 1] << 8)
             | ((uint32_t)(uint8_t)text[i * 4 + 2] << 16)
             | ((uint32_t)(uint8_t)text[i * 4 + 3] << 24);
    }
    M[8] = 0x00000080u;
    for (int i = 9; i < 14; i++) {
        M[i] = 0;
    }
    M[14] = 256u; /* 32 字节 = 256 bit */
    M[15] = 0;
}

static void md5_transform_multi(uint32_t a[MD5_MB], uint32_t b[MD5_MB],
                                uint32_t c[MD5_MB], uint32_t d[MD5_MB],
                                const uint32_t M[MD5_MB][16]) {
    uint32_t ia[MD5_MB], ib[MD5_MB], ic[MD5_MB], id[MD5_MB];
    for (int k = 0; k < MD5_MB; k++) {
        ia[k] = a[k];
        ib[k] = b[k];
        ic[k] = c[k];
        id[k] = d[k];
    }

    for (int i = 0; i < 64; i++) {
        uint32_t t = T[i];
        uint32_t s = S[i];
        int g;
        int round;
        if (i < 16) {
            g = i;
            round = 0;
        } else if (i < 32) {
            g = (5 * i + 1) & 15;
            round = 1;
        } else if (i < 48) {
            g = (3 * i + 5) & 15;
            round = 2;
        } else {
            g = (7 * i) & 15;
            round = 3;
        }

        for (int k = 0; k < MD5_MB; k++) {
            uint32_t f;
            if (round == 0) {
                f = (b[k] & c[k]) | (~b[k] & d[k]);
            } else if (round == 1) {
                f = (d[k] & b[k]) | (~d[k] & c[k]);
            } else if (round == 2) {
                f = b[k] ^ c[k] ^ d[k];
            } else {
                f = c[k] ^ (b[k] | ~d[k]);
            }
            uint32_t tmp = a[k] + f + t + M[k][g];
            a[k] = d[k];
            d[k] = c[k];
            c[k] = b[k];
            b[k] = b[k] + rotl32(tmp, s);
        }
    }

    for (int k = 0; k < MD5_MB; k++) {
        a[k] += ia[k];
        b[k] += ib[k];
        c[k] += ic[k];
        d[k] += id[k];
    }
}

static void index_scores_multi(uint64_t start_hi, uint64_t start_lo, uint64_t seed,
                               uint32_t mode, size_t count, uint8_t *out) {
    uint64_t hi = start_hi;
    uint64_t lo = start_lo;
    size_t i = 0;
    while (i + MD5_MB <= count) {
        char texts[MD5_MB][32];
        uint32_t M[MD5_MB][16];
        uint32_t a[MD5_MB], b[MD5_MB], c[MD5_MB], d[MD5_MB];
        for (int k = 0; k < MD5_MB; k++) {
            candidate_text(hi, lo, seed, mode, texts[k]);
            build_block_words(texts[k], M[k]);
            a[k] = 0x67452301u;
            b[k] = 0xefcdab89u;
            c[k] = 0x98badcfeu;
            d[k] = 0x10325476u;
            if (++lo == 0) {
                ++hi;
            }
        }
        md5_transform_multi(a, b, c, d, M);
        for (int k = 0; k < MD5_MB; k++) {
            uint8_t digest[16];
            state_to_bytes(a[k], b[k], c[k], d[k], digest);
            out[i + (size_t)k] = prefix_score((const uint8_t *)texts[k], 32, digest);
        }
        i += MD5_MB;
    }
    if (i < count) {
        index_scores_scalar(hi, lo, seed, mode, count - i, out + i);
    }
}

#if MD5FP_X86

__attribute__((target("avx2")))
static inline __m256i rotl256(__m256i x, int n) {
    __m256i left = _mm256_sllv_epi32(x, _mm256_set1_epi32(n));
    __m256i right = _mm256_srlv_epi32(x, _mm256_set1_epi32(32 - n));
    return _mm256_or_si256(left, right);
}

__attribute__((target("avx2")))
static void index_scores_avx2(uint64_t start_hi, uint64_t start_lo, uint64_t seed,
                              uint32_t mode, size_t count, uint8_t *out) {
    uint64_t hi = start_hi;
    uint64_t lo = start_lo;
    size_t i = 0;
    while (i + 8 <= count) {
        char texts[8][32];
        uint32_t w[8][8];
        for (int k = 0; k < 8; k++) {
            candidate_text(hi, lo, seed, mode, texts[k]);
            for (int j = 0; j < 8; j++) {
                w[k][j] = (uint32_t)(uint8_t)texts[k][j * 4]
                        | ((uint32_t)(uint8_t)texts[k][j * 4 + 1] << 8)
                        | ((uint32_t)(uint8_t)texts[k][j * 4 + 2] << 16)
                        | ((uint32_t)(uint8_t)texts[k][j * 4 + 3] << 24);
            }
            if (++lo == 0) {
                ++hi;
            }
        }

        __m256i M[16];
        for (int j = 0; j < 8; j++) {
            M[j] = _mm256_setr_epi32(
                (int)w[0][j], (int)w[1][j], (int)w[2][j], (int)w[3][j],
                (int)w[4][j], (int)w[5][j], (int)w[6][j], (int)w[7][j]);
        }
        M[8] = _mm256_set1_epi32(0x00000080);
        for (int j = 9; j < 14; j++) {
            M[j] = _mm256_setzero_si256();
        }
        M[14] = _mm256_set1_epi32(256);
        M[15] = _mm256_setzero_si256();

        __m256i A = _mm256_set1_epi32(0x67452301u);
        __m256i B = _mm256_set1_epi32(0xefcdab89u);
        __m256i C = _mm256_set1_epi32(0x98badcfeu);
        __m256i D = _mm256_set1_epi32(0x10325476u);
        __m256i A0 = A, B0 = B, C0 = C, D0 = D;

        for (int step = 0; step < 64; step++) {
            __m256i f;
            int g;
            if (step < 16) {
                f = _mm256_or_si256(_mm256_and_si256(B, C),
                                    _mm256_andnot_si256(B, D));
                g = step;
            } else if (step < 32) {
                f = _mm256_or_si256(_mm256_and_si256(D, B),
                                    _mm256_andnot_si256(D, C));
                g = (5 * step + 1) & 15;
            } else if (step < 48) {
                f = _mm256_xor_si256(_mm256_xor_si256(B, C), D);
                g = (3 * step + 5) & 15;
            } else {
                __m256i notD = _mm256_xor_si256(D, _mm256_set1_epi32(-1));
                f = _mm256_xor_si256(C, _mm256_or_si256(B, notD));
                g = (7 * step) & 15;
            }

            __m256i tmp = _mm256_add_epi32(
                _mm256_add_epi32(A, f),
                _mm256_add_epi32(_mm256_set1_epi32((int)T[step]), M[g]));
            A = D;
            D = C;
            C = B;
            B = _mm256_add_epi32(B, rotl256(tmp, (int)S[step]));
        }

        A = _mm256_add_epi32(A, A0);
        B = _mm256_add_epi32(B, B0);
        C = _mm256_add_epi32(C, C0);
        D = _mm256_add_epi32(D, D0);

        uint32_t sa[8], sb[8], sc[8], sd[8];
        _mm256_storeu_si256((__m256i *)sa, A);
        _mm256_storeu_si256((__m256i *)sb, B);
        _mm256_storeu_si256((__m256i *)sc, C);
        _mm256_storeu_si256((__m256i *)sd, D);

        for (int k = 0; k < 8; k++) {
            uint8_t digest[16];
            state_to_bytes(sa[k], sb[k], sc[k], sd[k], digest);
            out[i + (size_t)k] = prefix_score((const uint8_t *)texts[k], 32, digest);
        }
        i += 8;
    }
    if (i < count) {
        index_scores_scalar(hi, lo, seed, mode, count - i, out + i);
    }
}

__attribute__((target("avx512f")))
static inline __m512i rotl512(__m512i x, int n) {
    __m512i left = _mm512_sllv_epi32(x, _mm512_set1_epi32(n));
    __m512i right = _mm512_srlv_epi32(x, _mm512_set1_epi32(32 - n));
    return _mm512_or_si512(left, right);
}

__attribute__((target("avx512f")))
static void index_scores_avx512(uint64_t start_hi, uint64_t start_lo, uint64_t seed,
                                uint32_t mode, size_t count, uint8_t *out) {
    uint64_t hi = start_hi;
    uint64_t lo = start_lo;
    size_t i = 0;
    while (i + 16 <= count) {
        char texts[16][32];
        uint32_t w[16][8];
        for (int k = 0; k < 16; k++) {
            candidate_text(hi, lo, seed, mode, texts[k]);
            for (int j = 0; j < 8; j++) {
                w[k][j] = (uint32_t)(uint8_t)texts[k][j * 4]
                        | ((uint32_t)(uint8_t)texts[k][j * 4 + 1] << 8)
                        | ((uint32_t)(uint8_t)texts[k][j * 4 + 2] << 16)
                        | ((uint32_t)(uint8_t)texts[k][j * 4 + 3] << 24);
            }
            if (++lo == 0) {
                ++hi;
            }
        }

        __m512i M[16];
        for (int j = 0; j < 8; j++) {
            M[j] = _mm512_setr_epi32(
                (int)w[0][j], (int)w[1][j], (int)w[2][j], (int)w[3][j],
                (int)w[4][j], (int)w[5][j], (int)w[6][j], (int)w[7][j],
                (int)w[8][j], (int)w[9][j], (int)w[10][j], (int)w[11][j],
                (int)w[12][j], (int)w[13][j], (int)w[14][j], (int)w[15][j]);
        }
        M[8] = _mm512_set1_epi32(0x00000080);
        for (int j = 9; j < 14; j++) {
            M[j] = _mm512_setzero_si512();
        }
        M[14] = _mm512_set1_epi32(256);
        M[15] = _mm512_setzero_si512();

        __m512i A = _mm512_set1_epi32((int)0x67452301u);
        __m512i B = _mm512_set1_epi32((int)0xefcdab89u);
        __m512i C = _mm512_set1_epi32((int)0x98badcfeu);
        __m512i D = _mm512_set1_epi32((int)0x10325476u);
        __m512i A0 = A, B0 = B, C0 = C, D0 = D;

        for (int step = 0; step < 64; step++) {
            __m512i f;
            int g;
            if (step < 16) {
                f = _mm512_or_si512(_mm512_and_si512(B, C),
                                    _mm512_andnot_si512(B, D));
                g = step;
            } else if (step < 32) {
                f = _mm512_or_si512(_mm512_and_si512(D, B),
                                    _mm512_andnot_si512(D, C));
                g = (5 * step + 1) & 15;
            } else if (step < 48) {
                f = _mm512_xor_si512(_mm512_xor_si512(B, C), D);
                g = (3 * step + 5) & 15;
            } else {
                __m512i notD = _mm512_xor_si512(D, _mm512_set1_epi32(-1));
                f = _mm512_xor_si512(C, _mm512_or_si512(B, notD));
                g = (7 * step) & 15;
            }

            __m512i tmp = _mm512_add_epi32(
                _mm512_add_epi32(A, f),
                _mm512_add_epi32(_mm512_set1_epi32((int)T[step]), M[g]));
            A = D;
            D = C;
            C = B;
            B = _mm512_add_epi32(B, rotl512(tmp, (int)S[step]));
        }

        A = _mm512_add_epi32(A, A0);
        B = _mm512_add_epi32(B, B0);
        C = _mm512_add_epi32(C, C0);
        D = _mm512_add_epi32(D, D0);

        uint32_t sa[16], sb[16], sc[16], sd[16];
        _mm512_storeu_si512((void *)sa, A);
        _mm512_storeu_si512((void *)sb, B);
        _mm512_storeu_si512((void *)sc, C);
        _mm512_storeu_si512((void *)sd, D);

        for (int k = 0; k < 16; k++) {
            uint8_t digest[16];
            state_to_bytes(sa[k], sb[k], sc[k], sd[k], digest);
            out[i + (size_t)k] = prefix_score((const uint8_t *)texts[k], 32, digest);
        }
        i += 16;
    }
    if (i < count) {
        index_scores_multi(hi, lo, seed, mode, count - i, out + i);
    }
}

#endif /* MD5FP_X86 */

int md5fp_has_avx2(void) {
#if MD5FP_X86
    __builtin_cpu_init();
    return __builtin_cpu_supports("avx2") ? 1 : 0;
#else
    return 0;
#endif
}

int md5fp_has_avx512(void) {
#if MD5FP_X86
    __builtin_cpu_init();
    return __builtin_cpu_supports("avx512f") ? 1 : 0;
#else
    return 0;
#endif
}

static int impl_choice(void) {
    const char *env = getenv("MD5FP_IMPL");
    if (env != NULL) {
        if (strcmp(env, "scalar") == 0) {
            return 0;
        }
        if (strcmp(env, "multibuffer") == 0) {
            return 1;
        }
        if (strcmp(env, "avx2") == 0) {
            return md5fp_has_avx2() ? 2 : 1;
        }
        if (strcmp(env, "avx512") == 0) {
            if (md5fp_has_avx512()) {
                return 3;
            }
            return md5fp_has_avx2() ? 2 : 1;
        }
    }
    if (md5fp_has_avx512()) {
        return 3;
    }
    return md5fp_has_avx2() ? 2 : 1;
}

void md5fp_index_scores_batch(uint64_t start_hi, uint64_t start_lo, uint64_t seed,
                              uint32_t mode, size_t count, uint8_t *out) {
    if (count == 0) {
        return;
    }
    if (count < MD5_MB) {
        index_scores_scalar(start_hi, start_lo, seed, mode, count, out);
        return;
    }

    int impl = impl_choice();
#if MD5FP_X86
    if (impl == 3) {
        index_scores_avx512(start_hi, start_lo, seed, mode, count, out);
        return;
    }
    if (impl == 2) {
        index_scores_avx2(start_hi, start_lo, seed, mode, count, out);
        return;
    }
#endif
    if (impl == 0) {
        index_scores_scalar(start_hi, start_lo, seed, mode, count, out);
    } else {
        index_scores_multi(start_hi, start_lo, seed, mode, count, out);
    }
}
