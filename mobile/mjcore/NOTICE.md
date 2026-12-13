# mjcore — 元のコードとライセンス

mjcore は Mortal の `libriichi`（Rust）の一部を、pyo3 なしで WebAssembly（wasm32-unknown-unknown）に
するために写した物。

- 元: Mortal（https://github.com/Equim-chan/Mortal）の `libriichi/src`
  - コミット `0cff2b52982be5b1163aa9a62fb01f03ce91e0d2`（このプロジェクトの `vendor\Mortal`）
- ライセンス: **AGPL-3.0-or-later**（元と同じ。この箱も同じライセンス）
  - Copyright (C) Equim and Mortal contributors。全文は `vendor\Mortal\LICENSE`
  - AGPL なので、これを入れたページを人に使わせる（ネット越しも含む）なら、使う人がこの箱と変えた所の
    ソースを手に入れられるようにしておくこと。

判定・数え方・局面の数字（obs）・手の選び方は、元のコードを 1 行も変えずに使っている。
変えたのは Python との受け渡し（pyo3・numpy）・並列化（rayon・スレッド）・時間の測り方（`Instant`）だけ。
例外が 1 つある（下の「exp を f64 で計算する」）。元と同じ答えになるようにするための変更。

`src\` は元と同じ名前・同じ並び。元と比べるには:
```
git diff --no-index vendor/Mortal/libriichi/src mobile/mjcore/src
```

## そのまま写したファイル（1 バイトも変えていない）

```
algo/mod.rs  algo/agari.rs  algo/point.rs  algo/shanten.rs
algo/sp/mod.rs  algo/sp/calc.rs  algo/sp/candidate.rs  algo/sp/state.rs  algo/sp/tile.rs
algo/data/agari.bin.gz  algo/data/shanten_jihai.bin.gz  algo/data/shanten_suhai.bin.gz  algo/data/uradora_prob_table.txt
state/agent_helper.rs  state/item.rs  state/sp_tables.rs  state/update.rs  state/test.rs
mjai/event.rs
array.rs  chi_type.rs  hand.rs  macros.rs  rankings.rs  tile.rs  vec_ops.rs
```
シャンテン数と和了の表は元と同じく `include_bytes!` で中に入っているので、ファイルを読まずに動く。

## pyo3 の所だけ消したファイル（中身の行は同じ）

| ファイル | 消した物 |
|---|---|
| `consts.rs` | `use pyo3`・`use crate::py_helper`・`#[pyfunction]` 2 つ・`register_module` |
| `state/mod.rs` | `use pyo3`・`use crate::py_helper`・`register_module` |
| `state/player_state.rs` | `use pyo3`・`#[pyclass]`・`#[pymethods]`・`#[new]`・`#[pyo3(name = …)]`（`update_json` などの本体は残した） |
| `state/getter.rs` | `use pyo3`・`#[pymethods]`・`#[getter]`・`#[pyo3(name = …)]`（`*_py` の本体は残した。使っていない） |
| `state/action.rs` | `use pyo3`・`#[pyclass]`・`#[pyo3(get)]`・`#[pymethods]`・`#[getter]` |
| `state/obs_repr.rs` | `use numpy`・`use pyo3`・`#[pymethods] encode_obs_py`（numpy の配列にする所）。ほかに下の exp の 2 行 |

### exp を f64 で計算する（obs_repr.rs の 2 行）

河の牌の「古さ」の数字 `(-0.2 * (max_kawa_len - 1 - turn) as f32).exp()`（v3・v4 の自分の河と他家の河）を
`exp_f32(...)`（`src\exp_compat.rs`。`f64` で exp して `f32` に丸める）に変えた。

- 理由: 元の Python 版（Windows の libriichi.pyd）の `f32::exp` は Windows の C ランタイム（UCRT）の `expf` で、
  正しく丸めた値を返す。wasm の `f32::exp` は Rust の libm（musl）で、いくつかの値で最後の 1 桁（1 ulp）ずれる
  （例: exp(-2.2) が 0x3de2ecc4、元は 0x3de2ecc3）。そのままだと局面の数字が元とビット単位で合わなかった
  （自動対局 1 半荘で 1242 局面中 226 がずれた）。
- `f64` で計算して `f32` に丸めると、Windows の `expf` と同じ値になる（引数になりうる k = 0〜255 全部で確かめた。
  `cargo test` の `same_as_ucrt_expf`）。wasm の中でも同じ値になることを `mj_selftest_exp()` が確かめる
  （0 なら全部同じ。k = 0〜63 を元の値の表と比べる。河は 30 枚を超えないので足りる）。
- RBF の `exp`（同じファイルの 85 行目あたり）は v2・v3 だけで使う。Mortal の今のモデル（v4）では通らないので変えていない。

## 書き直したファイル（流れは元のまま、受け渡しだけ変えた）

| ファイル | 元 | 変えた所 |
|---|---|---|
| `agent/defs.rs` | `BatchAgent`・`Agent` トレイトなど | `BatchAgent` トレイトだけ残した（`InvisibleState`・`GameResult` など対戦場用の物を消した） |
| `agent/mod.rs` | 全部の打ち手の登録 | `MortalBatchAgent` だけ |
| `agent/mortal.rs` | `MortalBatchAgent`（Python の engine を呼ぶ） | `set_scene`・`gen_meta`・`get_reaction`（和了の見張りも）は元のまま。推論は外（JS の infer）に出し、`set_eval_result` で結果を受け取る。`evaluate()` の「合法でない所を -inf・いちばん高い所（同点は小さい番号）・is_greedy は真」は engine.py の貪欲と同じに書いた。`rayon::spawn` で並べていた局面の数字づくりは、同じ順（槓の方が先）でその場で作る。`Instant` の代わりに推論の時間を外から受け取る（`eval_time_ns`） |
| `mjai/bot.rs` | `Bot::react`（1 行入れて 1 行返す） | `react_begin`（通知を当てて局面の数字を作る）と `react_finish`（評価値から手を作る）に 2 つに分けた。間で JS が推論する。start_game・end_kyoku・end_game・can_act の扱いは元のまま |
| `mjai/mod.rs` | | `Bot` と `Event` などだけ出す |
| `lib.rs` | pyo3 のモジュールの登録 | 使う mod の宣言だけ |

## 足したファイル

- `src/ffi.rs` — JS から呼ぶ素の C ABI（wasm-bindgen は使わない）。文字列は JSON を線形メモリで受け渡す。
  使い方は `mobile\web\mjcore.js`。
- `src/exp_compat.rs` — 上の exp。
- `.cargo/config.toml` — `__stack_pointer` を外に出す（panic の trap の後に JS が戻す）。
- `build.ps1` — ビルド（`powershell -ExecutionPolicy Bypass -File mobile\mjcore\build.ps1 [-Test]`）。

## 写していないファイル

`agent/{akochan,batchify,mjai_log,py_agent,tsumogiri}.rs`・`arena/*`・`dataset/*`・`bin/*`・`py_helper.rs`・`stat.rs`
（対戦場・学習用データ・統計・ほかの打ち手。ブラウザでは要らない）。

## 依存の違い（Cargo.toml）

- 外した: pyo3・pyo3-log・log・numpy・rayon・indicatif・crossbeam・parking_lot・rand・rand_chacha・sha3（テストだけで使う）・
  glob・derive_more・mimalloc
- `ahash`: `default-features = false, features = ["std", "no-rng"]`（乱数の種を取る getrandom が wasm で作れないため。
  AHashMap は牌の名前の表と一人麻雀の計算の覚え書きにしか使っていないので、種が変わっても答えは変わらない）
- `boomphf`: `default-features = false`（並列の機能を切る）
- `ndarray`: `default-features = false, features = ["std"]`
- リリース: `opt-level = 3`・`lto = true`・`codegen-units = 1`・`panic = "abort"`・`strip = true`
  （panic は wasm では trap になる。JS 側で MjCorePanic にする）
- `Cargo.lock` は元（`vendor\Mortal\Cargo.lock`）の写しから始めた（同じ版の依存を使うため。ビルドは `--offline`）
