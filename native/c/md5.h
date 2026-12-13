#ifndef MD5FP_MD5_H
#define MD5FP_MD5_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* 计算 MD5，输出 16 字节摘要。 */
void md5fp_md5(const uint8_t *data, size_t len, uint8_t out[16]);

/* 计算 MD5，输出 32 位小写 hex + NUL 到 out[33]。 */
void md5fp_md5_hex(const uint8_t *data, size_t len, char out[33]);

/* 批量：data 为 count 个定长（stride 字节）输入，out 为 count*32 个 hex 字符
 * （不带 NUL 分隔）。 */
void md5fp_md5_hex_batch(const uint8_t *data, size_t count, size_t stride, char *out);

/* 融合批量：对 count 个定长输入计算"输入与其 MD5 的公共前缀长度"（0..32），
 * 每个结果写一个字节到 out[count]。用于搜索热路径。 */
void md5fp_scores_batch(const uint8_t *data, size_t count, size_t stride, uint8_t *out);

/* 融合索引评分：对索引区间 [start, start+count)（128 位，hi/lo）按
 * mode（0=counter，1=splitmix）生成 32 位 hex 候选，计算 MD5 与公共前缀
 * 分数，写 count 字节到 out。整个"生成 → 哈希 → 比较"都在原生侧完成。 */
void md5fp_index_scores_batch(uint64_t start_hi, uint64_t start_lo, uint64_t seed,
                              uint32_t mode, size_t count, uint8_t *out);

/* 当前构建与 CPU 是否支持 AVX2 / AVX-512F。 */
int md5fp_has_avx2(void);
int md5fp_has_avx512(void);

#ifdef __cplusplus
}
#endif

#endif /* MD5FP_MD5_H */
