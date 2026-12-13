//! mjcore: Mortal の libriichi（コミット 0cff2b52982be5b1163aa9a62fb01f03ce91e0d2、AGPL-3.0-or-later）から、
//! 麻雀コーチのスマホ単体版に要る所だけを写した箱。pyo3 を使わないので WebAssembly（wasm32-unknown-unknown）になる。
//!
//! - 判定・数え方・局面の数字（state・algo・tile・hand・mjai::event・consts など）は元のファイルをそのまま写した。
//!   変えたのは Python との受け渡し（pyo3 の印と登録の関数）だけ。どのファイルから何を外したかは NOTICE.md。
//! - ボット（agent::mortal・mjai::bot）は、推論を外（ブラウザの onnxruntime-web）に出すために、
//!   「局面の数字を作る → 推論 → 手を作る」の 3 段に分けた。手の選び方は元のまま。
//! - 外から呼ぶ関数（素の C ABI）は ffi.rs。
#![allow(dead_code)] // 写したまま、ここでは呼ばない関数がある（Python 用の getter など）
#![allow(clippy::manual_range_patterns)] // because of matches_tu8

mod array;
mod consts;
pub mod exp_compat; // mjcore で足した（f32::exp を元の Windows 版と同じ値にする。中の説明を見る）
mod macros;
mod rankings;
mod vec_ops;

pub mod chi_type;
pub mod mjai;
pub mod state;

pub mod agent;
pub mod tile;

pub mod algo;
pub mod hand;

pub mod ffi;

pub use consts::{ACTION_SPACE, MAX_VERSION, obs_shape};
