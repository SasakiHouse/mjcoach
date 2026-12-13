// 元: vendor/Mortal/libriichi/src/agent/mortal.rs（MortalBatchAgent）
//
// 変えた所（受け渡しと並列化だけ。手の選び方は元のまま）:
// - Python のエンジン（engine.py の react_batch）を呼ぶ所を、推論の前後の 2 つに分けた。
//   set_scene で局面の数字を作って持っておく → 外（JS の onnxruntime-web）で推論 →
//   set_eval_result で評価値を受け取る（ここで engine.py の貪欲な選び方 = argmax をする）→ get_reaction。
//   ブラウザの推論は非同期なので、Rust から同期で Python を呼ぶ元の形は使えない。
// - rayon の spawn・WaitGroup・Mutex・Arc を外した（wasm32-unknown-unknown にスレッドは無い）。
//   局面の数字は set_scene の中でその場で作る。並びは元と同じ（槓の選び直しの方が先）。
// - std::time::Instant を外した（wasm32-unknown-unknown では実行時に落ちる）。
//   eval_time_ns には、外から渡された推論の時間（ナノ秒）をそのまま入れる。
// - オラクル（invisible_state）は使わないので外した（mortal.py も is_oracle = False）。
use super::BatchAgent;
use crate::consts::ACTION_SPACE;
use crate::mjai::{Event, EventExt, Metadata};
use crate::state::PlayerState;
use crate::{must_tile, tu8};

use anyhow::{Context, Result, ensure};
use ndarray::prelude::*;

pub struct MortalBatchAgent {
    version: u32,
    enable_quick_eval: bool,
    enable_rule_based_agari_guard: bool,
    name: String,
    player_ids: Vec<u8>,

    actions: Vec<usize>,
    q_values: Vec<[f32; ACTION_SPACE]>,
    masks_recv: Vec<[bool; ACTION_SPACE]>,
    is_greedy: Vec<bool>,
    /// 元は Duration。推論にかかった時間（ナノ秒、外から渡す）
    last_eval_elapsed_ns: u64,
    last_batch_size: usize,

    evaluated: bool,
    quick_eval_reactions: Vec<Option<Event>>,

    sync_fields: SyncFields,
}

struct SyncFields {
    states: Vec<Array2<f32>>,
    masks: Vec<Array1<bool>>,
    action_idxs: Vec<usize>,
    kan_action_idxs: Vec<Option<usize>>,
}

impl MortalBatchAgent {
    /// 元は engine（Python のオブジェクト）から name・version・enable_quick_eval・
    /// enable_rule_based_agari_guard を読んでいた。ここでは引数で受け取る。
    /// mortal.py と同じにするなら version = 4、enable_rule_based_agari_guard = true、
    /// enable_quick_eval = !review_mode（レビュー用モードなら false）。
    pub fn new(
        name: String,
        version: u32,
        enable_quick_eval: bool,
        enable_rule_based_agari_guard: bool,
        player_ids: &[u8],
    ) -> Result<Self> {
        ensure!(player_ids.iter().all(|&id| matches!(id, 0..=3)));

        let size = player_ids.len();
        let quick_eval_reactions = if enable_quick_eval {
            vec![None; size]
        } else {
            vec![]
        };
        let sync_fields = SyncFields {
            states: vec![],
            masks: vec![],
            action_idxs: vec![0; size],
            kan_action_idxs: vec![None; size],
        };

        Ok(Self {
            version,
            enable_quick_eval,
            enable_rule_based_agari_guard,
            name,
            player_ids: player_ids.to_vec(),

            actions: vec![],
            q_values: vec![],
            masks_recv: vec![],
            is_greedy: vec![],
            last_eval_elapsed_ns: 0,
            last_batch_size: 0,

            evaluated: false,
            quick_eval_reactions,

            sync_fields,
        })
    }

    /// 推論に渡す局面（set_scene で作ったもの）。並びは元の react_batch に渡す順と同じ。
    pub fn pending(&self) -> (&[Array2<f32>], &[Array1<bool>]) {
        (&self.sync_fields.states, &self.sync_fields.masks)
    }

    /// 元の evaluate() の後半。react_batch の戻り値（actions, q_values, masks, is_greedy）を、
    /// 外で推論した評価値 `q`（局面の数 × 46、行ごと）から engine.py と同じやり方で作る:
    /// - q_out は DQN の最後と同じく合法でない所を -inf にする（masked_fill(~mask, -inf)）
    /// - 手は q_out.argmax(-1)（torch の argmax は同じ値なら小さい番号）
    /// - boltzmann_epsilon = 0 なので is_greedy は全部 true
    pub fn set_eval_result(&mut self, q: &[f32], eval_elapsed_ns: u64) -> Result<()> {
        let n = self.sync_fields.states.len();
        ensure!(n > 0, "no pending state to evaluate");
        if q.len() != n * ACTION_SPACE {
            self.clear_pending();
            anyhow::bail!("q has {} values, expected {}", q.len(), n * ACTION_SPACE);
        }
        self.last_batch_size = n;

        self.sync_fields.states.clear();
        let masks: Vec<_> = self.sync_fields.masks.drain(..).collect();

        self.actions.clear();
        self.q_values.clear();
        self.masks_recv.clear();
        self.is_greedy.clear();
        for (row, mask) in q.chunks_exact(ACTION_SPACE).zip(masks) {
            let mut q_out = [0_f32; ACTION_SPACE];
            let mut m = [false; ACTION_SPACE];
            for i in 0..ACTION_SPACE {
                m[i] = mask[i];
                q_out[i] = if m[i] { row[i] } else { f32::NEG_INFINITY };
            }
            let mut best = 0;
            for i in 1..ACTION_SPACE {
                if q_out[i] > q_out[best] {
                    best = i;
                }
            }
            self.actions.push(best);
            self.q_values.push(q_out);
            self.masks_recv.push(m);
            self.is_greedy.push(true);
        }

        self.last_eval_elapsed_ns = eval_elapsed_ns;
        self.evaluated = true;
        Ok(())
    }

    /// 推論をやめた時に、作ってあった局面を捨てる。
    pub fn clear_pending(&mut self) {
        self.sync_fields.states.clear();
        self.sync_fields.masks.clear();
        self.evaluated = false;
    }

    /// set_scene の後、推論が要らない（quick eval で決まった）か。
    pub fn has_quick_reaction(&self, index: usize) -> bool {
        self.enable_quick_eval && self.quick_eval_reactions[index].is_some()
    }

    fn gen_meta(&self, state: &PlayerState, action_idx: usize) -> Metadata {
        let q_values = self.q_values[action_idx];
        let masks = self.masks_recv[action_idx];
        let is_greedy = self.is_greedy[action_idx];

        let mut mask_bits = 0;
        let q_values_compact = q_values
            .into_iter()
            .zip(masks)
            .enumerate()
            .filter(|&(_, (_, m))| m)
            .map(|(i, (q, _))| {
                mask_bits |= 0b1 << i;
                q
            })
            .collect();

        Metadata {
            q_values: Some(q_values_compact),
            mask_bits: Some(mask_bits),
            is_greedy: Some(is_greedy),
            shanten: Some(state.shanten()),
            at_furiten: Some(state.at_furiten()),
            ..Default::default()
        }
    }
}

impl BatchAgent for MortalBatchAgent {
    #[inline]
    fn name(&self) -> String {
        self.name.clone()
    }

    fn set_scene(&mut self, index: usize, _: &[EventExt], state: &PlayerState) -> Result<()> {
        self.evaluated = false;
        let cans = state.last_cans();

        if self.enable_quick_eval
            && cans.can_discard
            && !cans.can_riichi
            && !cans.can_tsumo_agari
            && !cans.can_ankan
            && !cans.can_kakan
            && !cans.can_ryukyoku
        {
            let candidates = state.discard_candidates_aka();
            let mut only_candidate = None;
            for (tile, &flag) in candidates.iter().enumerate() {
                if !flag {
                    continue;
                }
                match only_candidate.take() {
                    None => only_candidate = Some(tile),
                    Some(_) => break,
                }
            }

            if let Some(tile_id) = only_candidate {
                let actor = self.player_ids[index];
                let pai = must_tile!(tile_id);
                let tsumogiri = state.last_self_tsumo().is_some_and(|t| t == pai);
                let ev = Event::Dahai {
                    actor,
                    pai,
                    tsumogiri,
                };
                self.quick_eval_reactions[index] = Some(ev);
                return Ok(());
            }
        }

        let need_kan_select = if !cans.can_ankan && !cans.can_kakan {
            false
        } else if !self.enable_quick_eval {
            true
        } else {
            state.ankan_candidates().len() + state.kakan_candidates().len() > 1
        };

        let version = self.version;

        // 元はここを rayon::spawn で別のスレッドに出していた。中身は同じ。
        let kan = need_kan_select.then(|| state.encode_obs(version, true));
        let (feature, mask) = state.encode_obs(version, false);

        let SyncFields {
            states,
            masks,
            action_idxs,
            kan_action_idxs,
        } = &mut self.sync_fields;
        if let Some((kan_feature, kan_mask)) = kan {
            kan_action_idxs[index] = Some(states.len());
            states.push(kan_feature);
            masks.push(kan_mask);
        }

        action_idxs[index] = states.len();
        states.push(feature);
        masks.push(mask);

        Ok(())
    }

    fn get_reaction(
        &mut self,
        index: usize,
        _: &[EventExt],
        state: &PlayerState,
    ) -> Result<EventExt> {
        if self.enable_quick_eval
            && let Some(ev) = self.quick_eval_reactions[index].take()
        {
            return Ok(EventExt::no_meta(ev));
        }

        // 元はここで evaluate()（Python の react_batch）を呼んでいた。
        // ここでは先に set_eval_result で評価値を受け取っておく。
        ensure!(self.evaluated, "get_reaction before set_eval_result");

        let sync_fields = &mut self.sync_fields;
        let action_idx = sync_fields.action_idxs[index];
        let kan_select_idx = sync_fields.kan_action_idxs[index].take();

        let actor = self.player_ids[index];
        let akas_in_hand = state.akas_in_hand();
        let cans = state.last_cans();

        let orig_action = self.actions[action_idx];
        let action =
            if self.enable_rule_based_agari_guard && orig_action == 43 && !state.rule_based_agari()
            {
                // The engine wants agari, but the rule-based engine is against
                // it. In rule-based agari guard mode, it will force to execute
                // the best alternative option other than agari.
                let mut q_values = self.q_values[action_idx];
                q_values[43] = f32::MIN;
                q_values
                    .iter()
                    .enumerate()
                    .max_by(|(_, l), (_, r)| l.total_cmp(r))
                    .unwrap()
                    .0
            } else {
                orig_action
            };

        let event = match action {
            0..=36 => {
                ensure!(
                    cans.can_discard,
                    "failed discard check: {}",
                    state.brief_info()
                );

                let pai = must_tile!(action);
                let tsumogiri = state.last_self_tsumo().is_some_and(|t| t == pai);
                Event::Dahai {
                    actor,
                    pai,
                    tsumogiri,
                }
            }

            37 => {
                ensure!(
                    cans.can_riichi,
                    "failed riichi check: {}",
                    state.brief_info()
                );

                Event::Reach { actor }
            }

            38 => {
                ensure!(
                    cans.can_chi_low,
                    "failed chi low check: {}",
                    state.brief_info()
                );

                let pai = state
                    .last_kawa_tile()
                    .context("invalid state: no last kawa tile")?;
                let first = pai.next();

                let can_akaize_consumed = match pai.as_u8() {
                    tu8!(3m) | tu8!(4m) => akas_in_hand[0],
                    tu8!(3p) | tu8!(4p) => akas_in_hand[1],
                    tu8!(3s) | tu8!(4s) => akas_in_hand[2],
                    _ => false,
                };
                let consumed = if can_akaize_consumed {
                    [first.akaize(), first.next().akaize()]
                } else {
                    [first, first.next()]
                };
                Event::Chi {
                    actor,
                    target: cans.target_actor,
                    pai,
                    consumed,
                }
            }
            39 => {
                ensure!(
                    cans.can_chi_mid,
                    "failed chi mid check: {}",
                    state.brief_info()
                );

                let pai = state
                    .last_kawa_tile()
                    .context("invalid state: no last kawa tile")?;

                let can_akaize_consumed = match pai.as_u8() {
                    tu8!(4m) | tu8!(6m) => akas_in_hand[0],
                    tu8!(4p) | tu8!(6p) => akas_in_hand[1],
                    tu8!(4s) | tu8!(6s) => akas_in_hand[2],
                    _ => false,
                };
                let consumed = if can_akaize_consumed {
                    [pai.prev().akaize(), pai.next().akaize()]
                } else {
                    [pai.prev(), pai.next()]
                };
                Event::Chi {
                    actor,
                    target: cans.target_actor,
                    pai,
                    consumed,
                }
            }
            40 => {
                ensure!(
                    cans.can_chi_high,
                    "failed chi high check: {}",
                    state.brief_info()
                );

                let pai = state
                    .last_kawa_tile()
                    .context("invalid state: no last kawa tile")?;
                let last = pai.prev();

                let can_akaize_consumed = match pai.as_u8() {
                    tu8!(6m) | tu8!(7m) => akas_in_hand[0],
                    tu8!(6p) | tu8!(7p) => akas_in_hand[1],
                    tu8!(6s) | tu8!(7s) => akas_in_hand[2],
                    _ => false,
                };
                let consumed = if can_akaize_consumed {
                    [last.prev().akaize(), last.akaize()]
                } else {
                    [last.prev(), last]
                };
                Event::Chi {
                    actor,
                    target: cans.target_actor,
                    pai,
                    consumed,
                }
            }

            41 => {
                ensure!(cans.can_pon, "failed pon check: {}", state.brief_info());

                let pai = state
                    .last_kawa_tile()
                    .context("invalid state: no last kawa tile")?;

                let can_akaize_consumed = match pai.as_u8() {
                    tu8!(5m) => akas_in_hand[0],
                    tu8!(5p) => akas_in_hand[1],
                    tu8!(5s) => akas_in_hand[2],
                    _ => false,
                };
                let consumed = if can_akaize_consumed {
                    [pai.akaize(), pai.deaka()]
                } else {
                    [pai.deaka(); 2]
                };
                Event::Pon {
                    actor,
                    target: cans.target_actor,
                    pai,
                    consumed,
                }
            }

            42 => {
                ensure!(
                    cans.can_daiminkan || cans.can_ankan || cans.can_kakan,
                    "failed kan check: {}",
                    state.brief_info()
                );

                let ankan_candidates = state.ankan_candidates();
                let kakan_candidates = state.kakan_candidates();

                let tile = if let Some(kan_idx) = kan_select_idx {
                    let tile = must_tile!(self.actions[kan_idx]);
                    ensure!(
                        ankan_candidates.contains(&tile) || kakan_candidates.contains(&tile),
                        "kan choice not in kan candidates: {}",
                        state.brief_info()
                    );
                    tile
                } else if cans.can_daiminkan {
                    state
                        .last_kawa_tile()
                        .context("invalid state: no last kawa tile")?
                } else if cans.can_ankan {
                    ankan_candidates[0]
                } else {
                    kakan_candidates[0]
                };

                if cans.can_daiminkan {
                    let consumed = if tile.is_aka() {
                        [tile.deaka(); 3]
                    } else {
                        [tile.akaize(), tile, tile]
                    };
                    Event::Daiminkan {
                        actor,
                        target: cans.target_actor,
                        pai: tile,
                        consumed,
                    }
                } else if cans.can_ankan && ankan_candidates.contains(&tile.deaka()) {
                    Event::Ankan {
                        actor,
                        consumed: [tile.akaize(), tile, tile, tile],
                    }
                } else {
                    let can_akaize_target = match tile.as_u8() {
                        tu8!(5m) => akas_in_hand[0],
                        tu8!(5p) => akas_in_hand[1],
                        tu8!(5s) => akas_in_hand[2],
                        _ => false,
                    };
                    let (pai, consumed) = if can_akaize_target {
                        (tile.akaize(), [tile.deaka(); 3])
                    } else {
                        (tile.deaka(), [tile.akaize(), tile.deaka(), tile.deaka()])
                    };
                    Event::Kakan {
                        actor,
                        pai,
                        consumed,
                    }
                }
            }

            43 => {
                ensure!(
                    cans.can_agari(),
                    "failed hora check: {}",
                    state.brief_info(),
                );

                Event::Hora {
                    actor,
                    target: cans.target_actor,
                    deltas: None,
                    ura_markers: None,
                }
            }

            44 => {
                ensure!(
                    cans.can_ryukyoku,
                    "failed ryukyoku check: {}",
                    state.brief_info()
                );

                Event::Ryukyoku { deltas: None }
            }

            // 45
            _ => Event::None,
        };

        let mut meta = self.gen_meta(state, action_idx);
        // 元は get_reaction の中の時間も Instant で足していた（wasm では測れないので外の推論時間だけ）
        let eval_time_ns = self.last_eval_elapsed_ns;

        meta.eval_time_ns = Some(eval_time_ns);
        meta.batch_size = Some(self.last_batch_size);
        meta.kan_select = kan_select_idx.map(|kan_idx| Box::new(self.gen_meta(state, kan_idx)));

        Ok(EventExt {
            event,
            meta: Some(meta),
        })
    }
}
