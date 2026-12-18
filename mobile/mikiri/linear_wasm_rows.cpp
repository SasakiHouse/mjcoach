// Mikiri の linear_f32（行列の掛け算。推論の時間の 9 割がここ）の WebAssembly SIMD 版を、入力の行を
// 4 行ずつ（重みが bf16 の時は、さらに重みの 2 行ずつ）まとめて計算するようにした物。
// mobile/mikiri/build.sh が gemm.cpp の元の linear_f32 と差し替える（gemm.cpp の方は名前を変えて使わない）。
//
// 元の版（mikiri/core/gemm.cpp の __wasm_simd128__ の所）は、入力の 1 行ごとに重みの行をすべて読み直し、
// bf16 の重みを f32 に直す計算も 1 行ごとにやり直していた。ここでは重みの読み出しと直しを 4 行で使い回す。
// 各行の足し算の順番（4 レーンの和、k の進め方、端数、和の取り方、bias の足し方）は元の版と同じなので、
// 答えは元の版とビット単位で同じになる（確かめ方は mobile/mikiri/build.sh の終わりの説明）。
#include "mikiri/core/gemm.hpp"

#include <stdexcept>
#include <wasm_simd128.h>

namespace mikiri {
namespace {

inline float hsum_f32x4(v128_t v) {
    return wasm_f32x4_extract_lane(v, 0) + wasm_f32x4_extract_lane(v, 1) +
           wasm_f32x4_extract_lane(v, 2) + wasm_f32x4_extract_lane(v, 3);
}

inline void store(float* c, int32_t n, float r, const float* bias, bool add_to_c) {
    const float bv_bias = bias ? bias[n] : 0.0f;
    c[n] = add_to_c ? (c[n] + r + bv_bias) : (r + bv_bias);
}

inline v128_t bf16_lo(v128_t u16) { return wasm_i32x4_shl(wasm_u32x4_extend_low_u16x8(u16), 16); }
inline v128_t bf16_hi(v128_t u16) { return wasm_i32x4_shl(wasm_u32x4_extend_high_u16x8(u16), 16); }

// ---- 重みが bf16 の時
void rows1_bf16(int32_t N, int32_t K, const float* a0, const uint16_t* B, const float* bias, float* c0, bool add) {
    for (int32_t n = 0; n < N; ++n) {
        const uint16_t* b = B + static_cast<size_t>(n) * K;
        v128_t s = wasm_f32x4_splat(0.0f);
        int32_t k = 0;
        for (; k + 8 <= K; k += 8) {
            const v128_t u16 = wasm_v128_load(b + k);
            s = wasm_f32x4_add(s, wasm_f32x4_mul(wasm_v128_load(a0 + k), bf16_lo(u16)));
            s = wasm_f32x4_add(s, wasm_f32x4_mul(wasm_v128_load(a0 + k + 4), bf16_hi(u16)));
        }
        float r = hsum_f32x4(s);
        for (; k < K; ++k) r += a0[k] * bf16_to_f32(b[k]);
        store(c0, n, r, bias, add);
    }
}

void rows4_bf16(int32_t N, int32_t K, const float* a0, const float* a1, const float* a2, const float* a3,
                const uint16_t* B, const float* bias, float* c0, float* c1, float* c2, float* c3, bool add) {
    int32_t n0 = 0;
    for (; n0 + 2 <= N; n0 += 2) {
        const uint16_t* b = B + static_cast<size_t>(n0) * K;
        const uint16_t* bb = b + K;
        v128_t s0 = wasm_f32x4_splat(0.0f), s1 = s0, s2 = s0, s3 = s0, t0 = s0, t1 = s0, t2 = s0, t3 = s0;
        int32_t k = 0;
        for (; k + 8 <= K; k += 8) {
            const v128_t u16 = wasm_v128_load(b + k), w16 = wasm_v128_load(bb + k);
            const v128_t lo = bf16_lo(u16), hi = bf16_hi(u16), wlo = bf16_lo(w16), whi = bf16_hi(w16);
            v128_t x0 = wasm_v128_load(a0 + k), x1 = wasm_v128_load(a1 + k), x2 = wasm_v128_load(a2 + k), x3 = wasm_v128_load(a3 + k);
            s0 = wasm_f32x4_add(s0, wasm_f32x4_mul(x0, lo)); t0 = wasm_f32x4_add(t0, wasm_f32x4_mul(x0, wlo));
            s1 = wasm_f32x4_add(s1, wasm_f32x4_mul(x1, lo)); t1 = wasm_f32x4_add(t1, wasm_f32x4_mul(x1, wlo));
            s2 = wasm_f32x4_add(s2, wasm_f32x4_mul(x2, lo)); t2 = wasm_f32x4_add(t2, wasm_f32x4_mul(x2, wlo));
            s3 = wasm_f32x4_add(s3, wasm_f32x4_mul(x3, lo)); t3 = wasm_f32x4_add(t3, wasm_f32x4_mul(x3, wlo));
            x0 = wasm_v128_load(a0 + k + 4); x1 = wasm_v128_load(a1 + k + 4); x2 = wasm_v128_load(a2 + k + 4); x3 = wasm_v128_load(a3 + k + 4);
            s0 = wasm_f32x4_add(s0, wasm_f32x4_mul(x0, hi)); t0 = wasm_f32x4_add(t0, wasm_f32x4_mul(x0, whi));
            s1 = wasm_f32x4_add(s1, wasm_f32x4_mul(x1, hi)); t1 = wasm_f32x4_add(t1, wasm_f32x4_mul(x1, whi));
            s2 = wasm_f32x4_add(s2, wasm_f32x4_mul(x2, hi)); t2 = wasm_f32x4_add(t2, wasm_f32x4_mul(x2, whi));
            s3 = wasm_f32x4_add(s3, wasm_f32x4_mul(x3, hi)); t3 = wasm_f32x4_add(t3, wasm_f32x4_mul(x3, whi));
        }
        float r0 = hsum_f32x4(s0), r1 = hsum_f32x4(s1), r2 = hsum_f32x4(s2), r3 = hsum_f32x4(s3);
        float q0 = hsum_f32x4(t0), q1 = hsum_f32x4(t1), q2 = hsum_f32x4(t2), q3 = hsum_f32x4(t3);
        for (; k < K; ++k) {
            const float bv = bf16_to_f32(b[k]), wv = bf16_to_f32(bb[k]);
            r0 += a0[k] * bv; r1 += a1[k] * bv; r2 += a2[k] * bv; r3 += a3[k] * bv;
            q0 += a0[k] * wv; q1 += a1[k] * wv; q2 += a2[k] * wv; q3 += a3[k] * wv;
        }
        store(c0, n0, r0, bias, add); store(c1, n0, r1, bias, add); store(c2, n0, r2, bias, add); store(c3, n0, r3, bias, add);
        store(c0, n0 + 1, q0, bias, add); store(c1, n0 + 1, q1, bias, add); store(c2, n0 + 1, q2, bias, add); store(c3, n0 + 1, q3, bias, add);
    }
    for (int32_t n = n0; n < N; ++n) {
        const uint16_t* b = B + static_cast<size_t>(n) * K;
        v128_t s0 = wasm_f32x4_splat(0.0f), s1 = s0, s2 = s0, s3 = s0;
        int32_t k = 0;
        for (; k + 8 <= K; k += 8) {
            const v128_t u16 = wasm_v128_load(b + k);
            const v128_t lo = bf16_lo(u16), hi = bf16_hi(u16);
            s0 = wasm_f32x4_add(s0, wasm_f32x4_mul(wasm_v128_load(a0 + k), lo));
            s1 = wasm_f32x4_add(s1, wasm_f32x4_mul(wasm_v128_load(a1 + k), lo));
            s2 = wasm_f32x4_add(s2, wasm_f32x4_mul(wasm_v128_load(a2 + k), lo));
            s3 = wasm_f32x4_add(s3, wasm_f32x4_mul(wasm_v128_load(a3 + k), lo));
            s0 = wasm_f32x4_add(s0, wasm_f32x4_mul(wasm_v128_load(a0 + k + 4), hi));
            s1 = wasm_f32x4_add(s1, wasm_f32x4_mul(wasm_v128_load(a1 + k + 4), hi));
            s2 = wasm_f32x4_add(s2, wasm_f32x4_mul(wasm_v128_load(a2 + k + 4), hi));
            s3 = wasm_f32x4_add(s3, wasm_f32x4_mul(wasm_v128_load(a3 + k + 4), hi));
        }
        float r0 = hsum_f32x4(s0), r1 = hsum_f32x4(s1), r2 = hsum_f32x4(s2), r3 = hsum_f32x4(s3);
        for (; k < K; ++k) {
            const float bv = bf16_to_f32(b[k]);
            r0 += a0[k] * bv; r1 += a1[k] * bv; r2 += a2[k] * bv; r3 += a3[k] * bv;
        }
        store(c0, n, r0, bias, add); store(c1, n, r1, bias, add);
        store(c2, n, r2, bias, add); store(c3, n, r3, bias, add);
    }
}

// ---- 重みが f32 の時
void rows1_f32(int32_t N, int32_t K, const float* a0, const float* B, const float* bias, float* c0, bool add) {
    for (int32_t n = 0; n < N; ++n) {
        const float* b = B + static_cast<size_t>(n) * K;
        v128_t s = wasm_f32x4_splat(0.0f);
        int32_t k = 0;
        for (; k + 4 <= K; k += 4) s = wasm_f32x4_add(s, wasm_f32x4_mul(wasm_v128_load(a0 + k), wasm_v128_load(b + k)));
        float r = hsum_f32x4(s);
        for (; k < K; ++k) r += a0[k] * b[k];
        store(c0, n, r, bias, add);
    }
}

void rows4_f32(int32_t N, int32_t K, const float* a0, const float* a1, const float* a2, const float* a3,
               const float* B, const float* bias, float* c0, float* c1, float* c2, float* c3, bool add) {
    for (int32_t n = 0; n < N; ++n) {
        const float* b = B + static_cast<size_t>(n) * K;
        v128_t s0 = wasm_f32x4_splat(0.0f), s1 = s0, s2 = s0, s3 = s0;
        int32_t k = 0;
        for (; k + 4 <= K; k += 4) {
            const v128_t bv = wasm_v128_load(b + k);
            s0 = wasm_f32x4_add(s0, wasm_f32x4_mul(wasm_v128_load(a0 + k), bv));
            s1 = wasm_f32x4_add(s1, wasm_f32x4_mul(wasm_v128_load(a1 + k), bv));
            s2 = wasm_f32x4_add(s2, wasm_f32x4_mul(wasm_v128_load(a2 + k), bv));
            s3 = wasm_f32x4_add(s3, wasm_f32x4_mul(wasm_v128_load(a3 + k), bv));
        }
        float r0 = hsum_f32x4(s0), r1 = hsum_f32x4(s1), r2 = hsum_f32x4(s2), r3 = hsum_f32x4(s3);
        for (; k < K; ++k) {
            const float bv = b[k];
            r0 += a0[k] * bv; r1 += a1[k] * bv; r2 += a2[k] * bv; r3 += a3[k] * bv;
        }
        store(c0, n, r0, bias, add); store(c1, n, r1, bias, add);
        store(c2, n, r2, bias, add); store(c3, n, r3, bias, add);
    }
}

}  // namespace

void linear_f32(
    int32_t M, int32_t N, int32_t K,
    const float* A, const TensorView& B, const float* bias, float* C, bool add_to_c
) {
    if (B.shape.size() != 2 || B.shape[0] != N || B.shape[1] != K) {
        throw std::runtime_error("mikiri: linear_f32 weight shape mismatch");
    }
    const bool bf16 = B.dtype == DType::BF16;
    if (!bf16 && B.dtype != DType::F32) {
        throw std::runtime_error("mikiri: unsupported weight dtype in linear_f32");
    }
    const auto row = [&](int32_t m) { return A + static_cast<size_t>(m) * K; };
    const auto out = [&](int32_t m) { return C + static_cast<size_t>(m) * N; };
    int32_t m = 0;
    for (; m + 4 <= M; m += 4) {
        if (bf16) rows4_bf16(N, K, row(m), row(m + 1), row(m + 2), row(m + 3), B.bf16(), bias,
                             out(m), out(m + 1), out(m + 2), out(m + 3), add_to_c);
        else rows4_f32(N, K, row(m), row(m + 1), row(m + 2), row(m + 3), B.f32(), bias,
                       out(m), out(m + 1), out(m + 2), out(m + 3), add_to_c);
    }
    for (; m < M; ++m) {
        if (bf16) rows1_bf16(N, K, row(m), B.bf16(), bias, out(m), add_to_c);
        else rows1_f32(N, K, row(m), B.f32(), bias, out(m), add_to_c);
    }
}

}  // namespace mikiri
