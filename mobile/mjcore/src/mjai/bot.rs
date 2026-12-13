// 元: vendor/Mortal/libriichi/src/mjai/bot.rs（Bot.react）
//
// 変えた所: 元の react は「通知を当てる → set_scene → get_reaction（中で Python の推論を同期で呼ぶ）」を
// 1 回で行う。ブラウザの推論は非同期なので、推論の前（react_begin）と後（react_finish）の 2 つに分けた。
// 通知の当て方・何もできない時の判定・start_game / end_kyoku / end_game の扱いは元のまま。
use super::EventWithCanAct;
use super::{Event, EventExt};
use crate::agent::{BatchAgent, MortalBatchAgent};
use crate::state::PlayerState;

use anyhow::{Context, Result, ensure};
use ndarray::prelude::*;
use serde_json as json;

pub struct Bot {
    agent: MortalBatchAgent,
    state: PlayerState,
    log: Vec<EventExt>,
    waiting_eval: bool,
}

/// react_begin の結果
pub enum BotStep {
    /// 何もできない（元の react が None を返す所。mortal.py のレビュー用モードは
    /// `{"type":"none","meta":{"mask_bits":0}}` を出す）
    NoReaction,
    /// 推論なしで決まった（quick eval。レビュー用モードでは起きない）。返事の JSON
    Ready(String),
    /// 推論が要る。局面の数（1、槓の選び直しがあれば 2）
    NeedEval(usize),
}

impl Bot {
    /// mortal.py と同じ設定: version 4、rule_based_agari_guard あり、
    /// quick eval はレビュー用モードでない時だけ（review_mode = true なら切る）。
    pub fn new(player_id: u8, review_mode: bool) -> Result<Self> {
        ensure!(player_id < 4, "{player_id} is not in range [0, 3]");
        let agent =
            MortalBatchAgent::new("mortal".to_owned(), 4, !review_mode, true, &[player_id])?;
        let state = PlayerState::new(player_id);
        Ok(Self {
            agent,
            state,
            log: vec![],
            waiting_eval: false,
        })
    }

    #[must_use]
    pub const fn state(&self) -> &PlayerState {
        &self.state
    }

    /// 推論に渡す局面（NeedEval の時だけ中身がある）
    #[must_use]
    pub fn pending(&self) -> (&[Array2<f32>], &[Array1<bool>]) {
        self.agent.pending()
    }

    /// 元の react の前半。`line` は Mjai の通知 1 つ（JSON）。
    pub fn react_begin(&mut self, line: &str, can_act: bool) -> Result<BotStep> {
        ensure!(!self.waiting_eval, "react_finish has not been called");
        let data: EventWithCanAct =
            json::from_str(line).with_context(|| format!("failed to parse event {line}"))?;

        match data.event {
            Event::StartGame { .. } => {
                self.agent.start_game(0)?;
            }
            Event::EndKyoku => {
                self.log.clear();
                self.agent.end_kyoku(0)?;
            }
            Event::EndGame => {
                self.agent.end_game(0)?;
            }
            _ => {
                self.log.push(EventExt::no_meta(data.event.clone()));
            }
        };

        let cans = self.state.update(&data.event)?;
        if !can_act || matches!(data.can_act, Some(false)) || !cans.can_act() {
            return Ok(BotStep::NoReaction);
        }

        self.agent
            .set_scene(0, &self.log, &self.state)
            .context("failed to add state")?;

        if self.agent.has_quick_reaction(0) {
            let reaction = self
                .agent
                .get_reaction(0, &self.log, &self.state)
                .context("failed to get reaction")?;
            return Ok(BotStep::Ready(json::to_string(&reaction)?));
        }

        self.waiting_eval = true;
        Ok(BotStep::NeedEval(self.agent.pending().0.len()))
    }

    /// 推論が失敗した時に、待っている状態を取り消す（当てた通知はそのまま）。
    pub fn cancel_eval(&mut self) {
        self.waiting_eval = false;
        self.agent.clear_pending();
    }

    /// 元の react の後半。`q` は推論の結果（局面の数 × 46）。
    pub fn react_finish(&mut self, q: &[f32], eval_elapsed_ns: u64) -> Result<String> {
        ensure!(self.waiting_eval, "react_begin did not ask for evaluation");
        self.waiting_eval = false;
        self.agent.set_eval_result(q, eval_elapsed_ns)?;
        let reaction = self
            .agent
            .get_reaction(0, &self.log, &self.state)
            .context("failed to get reaction")?;

        let ret = json::to_string(&reaction)?;
        Ok(ret)
    }
}
