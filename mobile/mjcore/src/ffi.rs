//! 外（JavaScript）から呼ぶ関数。素の C ABI（wasm-bindgen は使わない）。
//!
//! 受け渡しの決まり:
//! - 文字列は UTF-8 のバイト列。JS は `mj_alloc` で場所を取って書き込み、呼んだ後 `mj_free` で返す。
//! - 結果（JSON か、失敗した時のメッセージ）は共通の出口に置く。場所は `mj_out_ptr`、長さは `mj_out_len`。
//!   次にどれかの関数を呼ぶと上書きされるので、すぐ読むこと。
//! - 戻り値の整数: 0 = 成功、1 = 失敗（出口にメッセージ）。ボットの `mj_bot_begin` だけは下に書いた別の決まり。
//! - panic（元のコードの assert など）は wasm では trap になり、JS 側では例外になる。
//!   その時のメッセージは `mj_panic_ptr` / `mj_panic_len` で読める。
//!
//! wasm32-unknown-unknown はスレッドが無いので、表（PlayerState とボットの一覧）は 1 つの static に置く。
use crate::consts::ACTION_SPACE;
use crate::mjai::{Bot, BotStep, Event};
use crate::state::{ActionCandidate, PlayerState};

use serde::Serialize;
use serde_json::{self as json, Value, json};
use std::fmt::Write as _;

struct PsSlot {
    st: PlayerState,
    obs: Vec<f32>,
    mask: Vec<u8>,
}

struct BotSlot {
    bot: Bot,
    q: Vec<f32>,
}

#[derive(Default)]
struct Globals {
    out: Vec<u8>,
    panic_msg: Vec<u8>,
    states: Vec<Option<Box<PsSlot>>>,
    bots: Vec<Option<Box<BotSlot>>>,
}

static mut G: Option<Globals> = None;

#[allow(clippy::mut_from_ref)]
fn g() -> &'static mut Globals {
    // SAFETY: wasm32-unknown-unknown は 1 スレッドだけで、JS から順に呼ばれる。
    // ネイティブのテストでは ffi を使わない。
    unsafe {
        let p = &raw mut G;
        (*p).get_or_insert_with(Globals::default)
    }
}

fn set_out(s: &str) {
    let out = &mut g().out;
    out.clear();
    out.extend_from_slice(s.as_bytes());
}

fn set_out_json<T: Serialize>(v: &T) -> i32 {
    match json::to_string(v) {
        Ok(s) => {
            set_out(&s);
            0
        }
        Err(e) => {
            set_out(&format!("{e:?}"));
            1
        }
    }
}

fn set_err(e: &anyhow::Error) -> i32 {
    // pyo3 が anyhow のエラーを Python の RuntimeError にする時と同じ書き方（Debug 表示）
    set_out(&format!("{e:?}"));
    1
}

/// # Safety
/// `ptr` は `mj_alloc` で取った場所で、`len` バイトの UTF-8 が入っていること。
unsafe fn input<'a>(ptr: *const u8, len: usize) -> &'a str {
    if len == 0 {
        return "";
    }
    // SAFETY: 呼び出し側の約束どおり
    let bytes = unsafe { std::slice::from_raw_parts(ptr, len) };
    std::str::from_utf8(bytes).unwrap_or("")
}

fn ps_slot(id: i32) -> Option<&'static mut PsSlot> {
    let i = usize::try_from(id).ok()?;
    g().states.get_mut(i)?.as_deref_mut()
}

fn bot_slot(id: i32) -> Option<&'static mut BotSlot> {
    let i = usize::try_from(id).ok()?;
    g().bots.get_mut(i)?.as_deref_mut()
}

fn insert<T>(list: &mut Vec<Option<Box<T>>>, v: T) -> i32 {
    if let Some(i) = list.iter().position(Option::is_none) {
        list[i] = Some(Box::new(v));
        i as i32
    } else {
        list.push(Some(Box::new(v)));
        (list.len() - 1) as i32
    }
}

// ---------------------------------------------------------------- 共通

/// 表（シャンテン数・和了の形）を先に読み込む。最初に 1 回呼ぶ（呼ばなくても初めて使った時に読まれる）。
/// panic した時のメッセージを残す仕組みもここで入れる。
#[unsafe(no_mangle)]
pub extern "C" fn mj_init() {
    std::panic::set_hook(Box::new(|info| {
        // pyo3 の PanicException と同じく、panic の文言だけを残す（場所は付けない）
        let payload = info.payload();
        let msg = if let Some(s) = payload.downcast_ref::<&str>() {
            (*s).to_owned()
        } else if let Some(s) = payload.downcast_ref::<String>() {
            s.clone()
        } else {
            "Box<dyn Any>".to_owned()
        };
        let p = &mut g().panic_msg;
        p.clear();
        p.extend_from_slice(msg.as_bytes());
    }));
    crate::algo::shanten::ensure_init();
    crate::algo::agari::ensure_init();
    // 牌の名前の表（tile.rs の LazyLock）も先に作る
    let _ = "1m".parse::<crate::tile::Tile>();
}

#[unsafe(no_mangle)]
pub extern "C" fn mj_alloc(len: usize) -> *mut u8 {
    let mut v = Vec::<u8>::with_capacity(len.max(1));
    let p = v.as_mut_ptr();
    std::mem::forget(v);
    p
}

/// # Safety
/// `mj_alloc(len)` が返した場所を、同じ `len` で 1 回だけ返すこと。
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mj_free(ptr: *mut u8, len: usize) {
    if ptr.is_null() {
        return;
    }
    // SAFETY: mj_alloc と同じ容量で作り直して捨てる
    unsafe { drop(Vec::from_raw_parts(ptr, 0, len.max(1))) };
}

#[unsafe(no_mangle)]
pub extern "C" fn mj_out_ptr() -> *const u8 {
    g().out.as_ptr()
}

#[unsafe(no_mangle)]
pub extern "C" fn mj_out_len() -> usize {
    g().out.len()
}

#[unsafe(no_mangle)]
pub extern "C" fn mj_panic_ptr() -> *const u8 {
    g().panic_msg.as_ptr()
}

#[unsafe(no_mangle)]
pub extern "C" fn mj_panic_len() -> usize {
    g().panic_msg.len()
}

#[unsafe(no_mangle)]
pub extern "C" fn mj_obs_rows() -> usize {
    crate::consts::obs_shape(4).0
}

// ---------------------------------------------------------------- PlayerState

/// libriichi.state.PlayerState(seat)。戻り値は番号（seat が 0〜3 でなければ -1）。
#[unsafe(no_mangle)]
pub extern "C" fn mj_ps_new(seat: u32) -> i32 {
    if seat > 3 {
        set_out(&format!("{seat} is not in range [0, 3]"));
        return -1;
    }
    let slot = PsSlot {
        st: PlayerState::new(seat as u8),
        obs: vec![],
        mask: vec![],
    };
    insert(&mut g().states, slot)
}

#[unsafe(no_mangle)]
pub extern "C" fn mj_ps_free(id: i32) {
    if let Ok(i) = usize::try_from(id)
        && let Some(s) = g().states.get_mut(i)
    {
        *s = None;
    }
}

/// ActionCandidate の全部の項目（Python の属性と同じ名前。計算で出す 5 つも入れる）
#[derive(Serialize)]
struct CansOut {
    can_discard: bool,
    can_chi_low: bool,
    can_chi_mid: bool,
    can_chi_high: bool,
    can_pon: bool,
    can_daiminkan: bool,
    can_kakan: bool,
    can_ankan: bool,
    can_riichi: bool,
    can_tsumo_agari: bool,
    can_ron_agari: bool,
    can_ryukyoku: bool,
    target_actor: u8,
    can_chi: bool,
    can_kan: bool,
    can_agari: bool,
    can_pass: bool,
    can_act: bool,
}

impl From<ActionCandidate> for CansOut {
    fn from(c: ActionCandidate) -> Self {
        Self {
            can_discard: c.can_discard,
            can_chi_low: c.can_chi_low,
            can_chi_mid: c.can_chi_mid,
            can_chi_high: c.can_chi_high,
            can_pon: c.can_pon,
            can_daiminkan: c.can_daiminkan,
            can_kakan: c.can_kakan,
            can_ankan: c.can_ankan,
            can_riichi: c.can_riichi,
            can_tsumo_agari: c.can_tsumo_agari,
            can_ron_agari: c.can_ron_agari,
            can_ryukyoku: c.can_ryukyoku,
            target_actor: c.target_actor,
            can_chi: c.can_chi(),
            can_kan: c.can_kan(),
            can_agari: c.can_agari(),
            can_pass: c.can_pass(),
            can_act: c.can_act(),
        }
    }
}

/// PlayerState.update(通知の JSON)。成功なら出口に ActionCandidate の JSON（CansOut）。
///
/// # Safety
/// `ptr`/`len` は `input` の約束どおり。
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mj_ps_update(id: i32, ptr: *const u8, len: usize) -> i32 {
    // SAFETY: 呼び出し側の約束どおり
    let line = unsafe { input(ptr, len) };
    let Some(slot) = ps_slot(id) else {
        set_out(&format!("no PlayerState {id}"));
        return 1;
    };
    // player_state.rs の update_json と同じ（JSON を Event にして update）
    let event: Event = match json::from_str(line) {
        Ok(ev) => ev,
        Err(e) => return set_err(&e.into()),
    };
    match slot.st.update(&event) {
        Ok(cans) => set_out_json(&CansOut::from(cans)),
        Err(e) => set_err(&e),
    }
}

fn tiles_str(tiles: &[crate::tile::Tile]) -> Vec<String> {
    tiles.iter().map(|t| t.to_string()).collect()
}

fn getter(st: &PlayerState, name: &str) -> Option<Value> {
    Some(match name {
        "player_id" => json!(st.player_id()),
        "kyoku" => json!(st.kyoku()),
        "honba" => json!(st.honba()),
        "kyotaku" => json!(st.kyotaku()),
        "is_oya" => json!(st.is_oya()),
        "tehai" => json!(st.tehai().to_vec()),
        "akas_in_hand" => json!(st.akas_in_hand()),
        "chis" => json!(st.chis()),
        "pons" => json!(st.pons()),
        "minkans" => json!(st.minkans()),
        "ankans" => json!(st.ankans()),
        "at_turn" => json!(st.at_turn()),
        "shanten" => json!(st.shanten()),
        "waits" => json!(st.waits().to_vec()),
        "last_cans" => json!(CansOut::from(st.last_cans())),
        "can_w_riichi" => json!(st.can_w_riichi()),
        "self_riichi_declared" => json!(st.self_riichi_declared()),
        "self_riichi_accepted" => json!(st.self_riichi_accepted()),
        "at_furiten" => json!(st.at_furiten()),
        "last_self_tsumo" => json!(st.last_self_tsumo().map(|t| t.to_string())),
        "last_kawa_tile" => json!(st.last_kawa_tile().map(|t| t.to_string())),
        "ankan_candidates" => json!(tiles_str(st.ankan_candidates())),
        "kakan_candidates" => json!(tiles_str(st.kakan_candidates())),
        _ => return None,
    })
}

/// Python の PlayerState にある getter・メソッドの名前（snapshot で全部まとめて返す）
const SNAPSHOT_NAMES: [&str; 23] = [
    "player_id",
    "kyoku",
    "honba",
    "kyotaku",
    "is_oya",
    "tehai",
    "akas_in_hand",
    "chis",
    "pons",
    "minkans",
    "ankans",
    "at_turn",
    "shanten",
    "waits",
    "last_cans",
    "can_w_riichi",
    "self_riichi_declared",
    "self_riichi_accepted",
    "at_furiten",
    "last_self_tsumo",
    "last_kawa_tile",
    "ankan_candidates",
    "kakan_candidates",
];

fn query(st: &PlayerState, req: &str) -> anyhow::Result<Value> {
    let req: Value = json::from_str(req)?;
    let name = req
        .get("name")
        .and_then(Value::as_str)
        .ok_or_else(|| anyhow::anyhow!("query needs a name"))?;
    let args = req.get("args").and_then(Value::as_array);
    let arg_str = |i: usize| -> anyhow::Result<&str> {
        args.and_then(|a| a.get(i))
            .and_then(Value::as_str)
            .ok_or_else(|| anyhow::anyhow!("{name}: argument {i} must be a string"))
    };

    if let Some(v) = getter(st, name) {
        return Ok(v);
    }
    match name {
        "snapshot" => {
            let mut m = json::Map::new();
            for n in SNAPSHOT_NAMES {
                m.insert(n.to_owned(), getter(st, n).unwrap_or(Value::Null));
            }
            Ok(Value::Object(m))
        }
        "validate_reaction" => {
            // player_state.rs の validate_reaction_json と同じ
            let action = json::from_str(arg_str(0)?)?;
            st.validate_reaction(&action)?;
            Ok(Value::Null)
        }
        "brief_info" => Ok(json!(st.brief_info())),
        // 以下は Python には無いが、画面やコーチで使えるもの
        "real_time_shanten" => Ok(json!(st.real_time_shanten())),
        "self_riichi" => Ok(json!([st.self_riichi_declared(), st.self_riichi_accepted()])),
        _ => anyhow::bail!("unknown query {name}"),
    }
}

/// PlayerState の getter やメソッドを名前で呼ぶ。`ptr` は {"name": "...", "args": [...]} の JSON。
/// 成功なら出口に値の JSON。
///
/// # Safety
/// `ptr`/`len` は `input` の約束どおり。
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mj_ps_query(id: i32, ptr: *const u8, len: usize) -> i32 {
    // SAFETY: 呼び出し側の約束どおり
    let req = unsafe { input(ptr, len) };
    let Some(slot) = ps_slot(id) else {
        set_out(&format!("no PlayerState {id}"));
        return 1;
    };
    match query(&slot.st, req) {
        Ok(v) => set_out_json(&v),
        Err(e) => set_err(&e),
    }
}

/// PlayerState.encode_obs(version, at_kan_select)。局面の数字は `mj_ps_obs_ptr`（f32 × 行数 × 34）、
/// 合法手は `mj_ps_mask_ptr`（u8 × 46）。行数は version 4 で 1012。
#[unsafe(no_mangle)]
pub extern "C" fn mj_ps_encode(id: i32, version: u32, at_kan_select: u32) -> i32 {
    let Some(slot) = ps_slot(id) else {
        set_out(&format!("no PlayerState {id}"));
        return 1;
    };
    // 版の検査は元のコード（obs_repr.rs の assert）に任せる。範囲外なら panic（元の Python では PanicException）
    let (obs, mask) = slot.st.encode_obs(version, at_kan_select != 0);
    slot.obs.clear();
    slot.obs.extend(obs.iter().copied());
    slot.mask.clear();
    slot.mask.extend(mask.iter().map(|&b| u8::from(b)));
    0
}

#[unsafe(no_mangle)]
pub extern "C" fn mj_ps_obs_ptr(id: i32) -> *const f32 {
    ps_slot(id).map_or(std::ptr::null(), |s| s.obs.as_ptr())
}

#[unsafe(no_mangle)]
pub extern "C" fn mj_ps_obs_len(id: i32) -> usize {
    ps_slot(id).map_or(0, |s| s.obs.len())
}

#[unsafe(no_mangle)]
pub extern "C" fn mj_ps_mask_ptr(id: i32) -> *const u8 {
    ps_slot(id).map_or(std::ptr::null(), |s| s.mask.as_ptr())
}

// ---------------------------------------------------------------- ボット

/// libriichi.mjai.Bot(engine, seat) と同じ。review_mode が 1 なら mortal.py の MORTAL_REVIEW_MODE=1 と同じ
/// （quick eval を切る）。戻り値は番号（失敗なら -1）。
#[unsafe(no_mangle)]
pub extern "C" fn mj_bot_new(seat: u32, review_mode: u32) -> i32 {
    if seat > 3 {
        set_out(&format!("{seat} is not in range [0, 3]"));
        return -1;
    }
    match Bot::new(seat as u8, review_mode != 0) {
        Ok(bot) => insert(&mut g().bots, BotSlot { bot, q: vec![] }),
        Err(e) => {
            set_err(&e);
            -1
        }
    }
}

#[unsafe(no_mangle)]
pub extern "C" fn mj_bot_free(id: i32) {
    if let Ok(i) = usize::try_from(id)
        && let Some(s) = g().bots.get_mut(i)
    {
        *s = None;
    }
}

/// 通知を 1 つ当てる（元の Bot.react の前半）。
/// 戻り値: -1 = 失敗（出口にメッセージ）、0 = 何もできない（返事は出さない。
/// mortal.py のレビュー用モードはここで `{"type":"none","meta":{"mask_bits":0}}` を出す）、
/// -2 = 推論なしで返事が決まった（出口に返事の JSON。quick eval の時だけ）、
/// 1 か 2 = 推論が要る局面の数。局面は `mj_bot_obs_ptr(id, k)`・`mj_bot_mask_ptr(id, k)`（k = 0..n）。
///
/// # Safety
/// `ptr`/`len` は `input` の約束どおり。
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mj_bot_begin(id: i32, ptr: *const u8, len: usize) -> i32 {
    // SAFETY: 呼び出し側の約束どおり
    let line = unsafe { input(ptr, len) };
    let Some(slot) = bot_slot(id) else {
        set_out(&format!("no bot {id}"));
        return -1;
    };
    match slot.bot.react_begin(line, true) {
        Ok(BotStep::NoReaction) => 0,
        Ok(BotStep::Ready(s)) => {
            set_out(&s);
            -2
        }
        Ok(BotStep::NeedEval(n)) => n as i32,
        Err(e) => {
            set_err(&e);
            -1
        }
    }
}

#[unsafe(no_mangle)]
pub extern "C" fn mj_bot_obs_ptr(id: i32, k: usize) -> *const f32 {
    bot_slot(id)
        .and_then(|s| s.bot.pending().0.get(k).map(|a| a.as_ptr()))
        .unwrap_or(std::ptr::null())
}

/// 合法手（bool の並び。Rust の bool は 1 バイトで 0 か 1）
#[unsafe(no_mangle)]
pub extern "C" fn mj_bot_mask_ptr(id: i32, k: usize) -> *const u8 {
    bot_slot(id)
        .and_then(|s| s.bot.pending().1.get(k).map(|a| a.as_ptr().cast::<u8>()))
        .unwrap_or(std::ptr::null())
}

/// 推論の結果（n × 46 の f32）を書き込む場所
#[unsafe(no_mangle)]
pub extern "C" fn mj_bot_q_ptr(id: i32, n: usize) -> *mut f32 {
    match bot_slot(id) {
        Some(s) => {
            s.q.clear();
            s.q.resize(n * ACTION_SPACE, 0.);
            s.q.as_mut_ptr()
        }
        None => std::ptr::null_mut(),
    }
}

/// 推論の結果から手を作る（元の Bot.react の後半）。`eval_ns` は推論にかかった時間（meta.eval_time_ns に入る）。
/// 成功なら出口に返事の JSON。
#[unsafe(no_mangle)]
pub extern "C" fn mj_bot_finish(id: i32, eval_ns: f64) -> i32 {
    let Some(slot) = bot_slot(id) else {
        set_out(&format!("no bot {id}"));
        return 1;
    };
    let q = std::mem::take(&mut slot.q);
    let r = slot.bot.react_finish(&q, eval_ns.max(0.) as u64);
    slot.q = q;
    match r {
        Ok(s) => {
            set_out(&s);
            0
        }
        Err(e) => set_err(&e),
    }
}

/// 推論が失敗した時に、待っている状態を取り消す（通知は当たったまま）。
#[unsafe(no_mangle)]
pub extern "C" fn mj_bot_cancel(id: i32) {
    if let Some(slot) = bot_slot(id) {
        slot.bot.cancel_eval();
    }
}

/// ボットが持っている PlayerState に、mj_ps_query と同じ問い合わせをする。
///
/// # Safety
/// `ptr`/`len` は `input` の約束どおり。
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mj_bot_query(id: i32, ptr: *const u8, len: usize) -> i32 {
    // SAFETY: 呼び出し側の約束どおり
    let req = unsafe { input(ptr, len) };
    let Some(slot) = bot_slot(id) else {
        set_out(&format!("no bot {id}"));
        return 1;
    };
    match query(slot.bot.state(), req) {
        Ok(v) => set_out_json(&v),
        Err(e) => set_err(&e),
    }
}

/// exp_compat の自己診断。0 なら局面の数字の exp が元（Windows 版）と同じ値になっている。
#[unsafe(no_mangle)]
pub extern "C" fn mj_selftest_exp() -> u32 {
    crate::exp_compat::selftest()
}

/// 版の情報（JSON）
#[unsafe(no_mangle)]
pub extern "C" fn mj_version() -> i32 {
    let mut s = String::new();
    let _ = write!(
        s,
        r#"{{"crate":"mjcore","version":"{}","libriichi_commit":"0cff2b52982be5b1163aa9a62fb01f03ce91e0d2","obs_shape":[{},34],"action_space":{}}}"#,
        env!("CARGO_PKG_VERSION"),
        crate::consts::obs_shape(4).0,
        ACTION_SPACE
    );
    set_out(&s);
    0
}
