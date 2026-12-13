"""Mortal のモデル（PyTorch）を、ブラウザで動かせる形（ONNX）に変える。スマホ単体版の mortal.onnx の作り方。

使い方（プロジェクトのフォルダで）:
  _cache\\mobile-spike\\venv\\Scripts\\python.exe mobile\\tools\\export_onnx.py [出力先]
    出力先を省くと _cache\\mobile-spike\\web\\mortal.onnx（scripts\\build_mobile.py が読む場所）

要る物:
  ・torch・onnx・onnxruntime・numpy が入った Python（本体の .venv には onnx を入れていない。下調べの時に
    _cache\\mobile-spike\\venv に入れた。作り直すなら: python -m venv … → pip install torch onnx onnxruntime numpy）
  ・models\\mortal-582500\\mortal_582500.pth（元のモデル）と vendor\\Mortal（ネットワークの定義と libriichi）
  ・logs\\selfplay\\*.mjson（答え合わせに使う実際の局面。python scripts\\m1_selfplay.py でできる）

やる事: 元のモデルを読む → torch.onnx.export（古い変換器、opset 18、バッチの大きさは可変）→ 実際の局面 600 個で
元と同じ答えかを確かめる（合法手の評価値の差・最善手が同じか・違法な手が -inf か）。違えば終了コード 1。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import torch

PROJ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJ / "vendor" / "Mortal" / "mortal"))

from libriichi.state import PlayerState  # noqa: E402
from model import DQN, Brain  # noqa: E402

OUT = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else PROJ / "_cache" / "mobile-spike" / "web" / "mortal.onnx"


def load_net() -> tuple[torch.nn.Module, dict]:
    state = torch.load(PROJ / "models" / "mortal-582500" / "mortal_582500.pth", weights_only=True, map_location="cpu")
    cfg = state["config"]
    version = cfg["control"].get("version", 1)
    brain = Brain(version=version, num_blocks=cfg["resnet"]["num_blocks"], conv_channels=cfg["resnet"]["conv_channels"]).eval()
    dqn = DQN(version=version).eval()
    brain.load_state_dict(state["mortal"])
    dqn.load_state_dict(state["current_dqn"])

    class Net(torch.nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.brain = brain
            self.dqn = dqn

        def forward(self, obs: torch.Tensor, mask: torch.Tensor) -> torch.Tensor:
            return self.dqn(self.brain(obs), mask)

    net = Net().eval()
    n_params = sum(p.numel() for p in net.parameters())
    info = {"version": version, "blocks": cfg["resnet"]["num_blocks"], "channels": cfg["resnet"]["conv_channels"],
            "params": n_params, "keys": sorted(state.keys())}
    return net, info


def real_samples(n_games: int = 6, limit: int = 600) -> tuple[np.ndarray, np.ndarray]:
    """自動対局の牌譜を 4 人それぞれの目で追い、判断の所の入力（obs と合法手）を集める。"""
    obs_list, mask_list = [], []
    files = sorted((PROJ / "logs" / "selfplay").glob("*.mjson"))[:n_games]
    if not files:
        sys.exit("答え合わせに使う牌譜が無い: logs\\selfplay\\*.mjson（python scripts\\m1_selfplay.py で Mortal 4 体の半荘を回すとできる）")
    for f in files:
        lines = [ln for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip()]
        for seat in range(4):
            ps = PlayerState(seat)
            for ln in lines:
                t = json.loads(ln)["type"]
                if t in ("start_game", "end_game"):
                    continue
                cans = ps.update(ln)
                if getattr(cans, "can_act", False):
                    obs, mask = ps.encode_obs(4, False)
                    obs_list.append(np.asarray(obs, dtype=np.float32))
                    mask_list.append(np.asarray(mask, dtype=bool))
                    if len(obs_list) >= limit:
                        return np.stack(obs_list), np.stack(mask_list)
    return np.stack(obs_list), np.stack(mask_list)


def main() -> None:
    net, info = load_net()
    print("model:", info)
    obs, mask = real_samples()
    print("samples:", obs.shape, mask.shape, "| legal actions per sample: min", int(mask.sum(1).min()), "max", int(mask.sum(1).max()))

    with torch.inference_mode():
        ref = net(torch.from_numpy(obs), torch.from_numpy(mask)).numpy()

    OUT.parent.mkdir(parents=True, exist_ok=True)
    ex = (torch.from_numpy(obs[:2]), torch.from_numpy(mask[:2]))
    torch.onnx.export(net, ex, str(OUT), dynamo=False, input_names=["obs", "mask"], output_names=["q"],
                      dynamic_axes={"obs": {0: "batch"}, "mask": {0: "batch"}, "q": {0: "batch"}}, opset_version=18)
    print(f"exported: {OUT} {OUT.stat().st_size / 1e6:.1f} MB")

    import onnxruntime as ort

    so = ort.SessionOptions()
    so.intra_op_num_threads = 1
    so.inter_op_num_threads = 1
    got = ort.InferenceSession(str(OUT), so, providers=["CPUExecutionProvider"]).run(["q"], {"obs": obs, "mask": mask})[0]
    diff = float(np.abs(np.where(mask, got - ref, 0.0)).max())
    same_best = float((np.where(mask, got, -np.inf).argmax(1) == np.where(mask, ref, -np.inf).argmax(1)).mean())
    masked_ok = bool(np.all(np.isneginf(got[~mask])))
    print(f"same answers as PyTorch? max difference on legal actions {diff:.2e}, "
          f"same best action {same_best * 100:.1f}% of {len(obs)}, illegal = -inf: {masked_ok}")
    if diff > 1e-3 or same_best < 1.0 or not masked_ok:
        sys.exit("元のモデルと答えが違う。この mortal.onnx は使わない")
    print("EXPORT OK")


if __name__ == "__main__":
    main()
