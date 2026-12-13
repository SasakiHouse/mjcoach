//! mjcore で足した: obs_repr.rs の河の経過の特徴（exp(-0.2 × 何巡前)）で使う `f32::exp` の代わり。
//!
//! 元の libriichi.pyd（Windows 版。Rust の f32::exp は UCRT の expf を呼ぶ）と、ここに来る入力 -0.2 × k の全部
//! （k = 0..=255。実際の牌譜では k は 30 未満）で同じ値になる。確かめ方:
//! - ネイティブ: 下のテスト（f32::exp の答えの表 NATIVE_EXP と比べる。表は Windows の f32::exp で作った）
//! - wasm: `mj_selftest_exp`（ffi.rs）が 0 を返すこと（mobile/tests の確かめで毎回呼ぶ）
//!
//! wasm32 の f32::exp（Rust の libm = musl の expf）は 1 ulp ずれる所がある（例: k = 11 で 0x3de2ecc4。
//! 本物は 0x3de2ecc3 で、こちらが正しく丸めた値）。そのままでは局面の数字がビット単位で一致しない。

/// f64 で計算して f32 に丸める（正しく丸めた expf になる。上の範囲では UCRT の expf と同じ）。
#[inline]
#[must_use]
pub fn exp_f32(x: f32) -> f32 {
    f64::from(x).exp() as f32
}

/// Windows（UCRT）の f32::exp(-0.2 × k) のビット（k = 0..64）
pub const NATIVE_EXP: [u32; 64] = [
    0x3f800000, 0x3f519857, 0x3f2b9a18, 0x3f0c7eeb, 0x3ee60e72, 0x3ebc5ab2, 0x3e9a3620, 0x3e7c83eb, 0x3e4ebdf6,
    0x3e29441c, 0x3e0a9555, 0x3de2ecc3, 0x3db9ca54, 0x3d981cbd, 0x3d7913fa, 0x3d4bed86, 0x3d26f644, 0x3d08b268,
    0x3cdfd5fe, 0x3cb742e9, 0x3c960aae, 0x3c75affd, 0x3c4926e4, 0x3c24b075, 0x3c06d60e, 0x3bdcc9ff, 0x3bb4c448,
    0x3b93ffd3, 0x3b7257dd, 0x3b4669ee, 0x3b227290, 0x3b050030, 0x3ad9c89b, 0x3ab24e62, 0x3a91fc16, 0x3a6f0b5d,
    0x3a43b683, 0x3a203c79, 0x3a0330bb, 0x39d6d1b0, 0x39afe108, 0x398fff63, 0x396bca54, 0x39410c81, 0x391e0e18,
    0x39016791, 0x38d3e520, 0x38ad7c1e, 0x388e0993, 0x386894b1, 0x383e6bce, 0x381be755, 0x37ff4939, 0x37d102b4,
    0x37ab1f97, 0x378c1aa1, 0x37656a3c, 0x373bd437, 0x3719c808, 0x36fbcfa6, 0x36ce2a62, 0x36a8cb4b, 0x368a3263,
    0x36624ac2,
];

/// exp_f32 が NATIVE_EXP と違う数（0 なら全部同じ）
#[must_use]
pub fn selftest() -> u32 {
    let mut bad = 0;
    for (k, &want) in NATIVE_EXP.iter().enumerate() {
        let x = -0.2_f32 * k as f32;
        if exp_f32(x).to_bits() != want {
            bad += 1;
        }
    }
    bad
}

#[cfg(test)]
mod test {
    use super::*;

    #[test]
    fn same_as_native_table() {
        assert_eq!(selftest(), 0);
    }

    #[test]
    #[cfg(all(target_os = "windows", target_env = "msvc"))]
    fn same_as_ucrt_expf() {
        for k in 0..=255_u32 {
            let x = -0.2_f32 * k as f32;
            assert_eq!(exp_f32(x).to_bits(), x.exp().to_bits(), "k = {k}");
        }
    }
}
