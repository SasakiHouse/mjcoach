"""Mortal 自身の卓エンジン（libriichi.arena）で自動対局させて、答え合わせ用の牌譜を作る。

使い方:  python scripts\\gen_reference_logs.py [セット数=25] [最初の種=20000]
  1 セット = 同じ牌山で席を替えた半荘 4 回。牌譜は tests\\reference_logs\\ に .json.gz で出る。

この牌譜には、Mortal の卓エンジンが計算した点の移動（deltas）が入っている。
tests\\test_reference_replay.py が、それをこちらの卓エンジンの計算と突き合わせる。
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

PROJ = Path(__file__).resolve().parents[1]
MORTAL_DIR = PROJ / "vendor" / "Mortal" / "mortal"
os.environ.setdefault("MORTAL_CFG", str(PROJ / "config" / "mortal.toml"))
os.chdir(MORTAL_DIR)           # Mortal のモジュールと設定の相対パスはここが基準
sys.path.insert(0, str(MORTAL_DIR))

import prelude  # noqa: F401,E402  (Mortal のログ設定)
import torch  # noqa: E402
from config import config  # noqa: E402
from engine import MortalEngine  # noqa: E402
from libriichi.arena import OneVsThree  # noqa: E402
from model import DQN, Brain  # noqa: E402


def make_engine(name: str) -> MortalEngine:
    state = torch.load(config["control"]["state_file"], weights_only=True, map_location=torch.device("cpu"))
    cfg = state["config"]
    version = cfg["control"].get("version", 1)
    brain = Brain(version=version, conv_channels=cfg["resnet"]["conv_channels"], num_blocks=cfg["resnet"]["num_blocks"]).eval()
    dqn = DQN(version=version).eval()
    brain.load_state_dict(state["mortal"])
    dqn.load_state_dict(state["current_dqn"])
    return MortalEngine(
        brain, dqn, is_oracle=False, version=version, device=torch.device("cpu"),
        enable_amp=False, enable_quick_eval=True, enable_rule_based_agari_guard=True, name=name,
    )


def main() -> None:
    sets = int(sys.argv[1]) if len(sys.argv) > 1 else 25
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else 20000
    out_dir = PROJ / "tests" / "reference_logs"
    out_dir.mkdir(parents=True, exist_ok=True)
    engine = make_engine("mortal")
    t0 = time.perf_counter()
    env = OneVsThree(disable_progress_bar=True, log_dir=str(out_dir))
    rankings = env.py_vs_py(challenger=engine, champion=engine, seed_start=(seed, 582500), seed_count=sets)
    print(f"{sets * 4} 半荘を {time.perf_counter() - t0:.0f} 秒で作成 → {out_dir}（順位の内訳 {rankings}）")


if __name__ == "__main__":
    main()
