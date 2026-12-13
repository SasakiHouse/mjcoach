// 元: vendor/Mortal/libriichi/src/agent/defs.rs
// 変えた所: 1 体ずつの Agent トレイトと、arena の GameResult・オラクル（invisible_state）を外した。
// BatchAgent の呼ばれ方（set_scene → get_reaction、start_game / end_kyoku / end_game）は元のまま。
use crate::mjai::EventExt;
use crate::state::PlayerState;

use anyhow::Result;

pub trait BatchAgent {
    fn name(&self) -> String;

    fn set_scene(&mut self, index: usize, log: &[EventExt], state: &PlayerState) -> Result<()>;

    fn get_reaction(
        &mut self,
        index: usize,
        log: &[EventExt],
        state: &PlayerState,
    ) -> Result<EventExt>;

    fn start_game(&mut self, index: usize) -> Result<()> {
        let _ = index;
        Ok(())
    }

    fn end_kyoku(&mut self, index: usize) -> Result<()> {
        let _ = index;
        Ok(())
    }

    fn end_game(&mut self, index: usize) -> Result<()> {
        let _ = index;
        Ok(())
    }
}
