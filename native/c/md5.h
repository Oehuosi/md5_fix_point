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

#ifdef __cplusplus
}
#endif

#endif /* MD5FP_MD5_H */
