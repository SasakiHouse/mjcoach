// 確かめ 2: 写し（mjcore.wasm）のボット＋ONNX（onnxruntime-web）が、Mortal 4 体の自動対局の記録
// （logs/selfplay/selfplay_<seed>.json の decisions）と同じ手を返すか。ブラウザで動かす（check.html?suite=bot）。
//
// 記録を作った時と同じく、4 席のボットに全部の通知を席の見え方（maskEvent）で渡し、返事を記録と比べる:
//   手（meta を除いた返事）/ meta.mask_bits / q_values の差 / is_greedy・shanten・at_furiten・batch_size /
//   kan_select（槓の選び直し）の中身
// 卓が聞かなかった通知（記録に無い所）でボットが手を返した数も数える（比べる相手が無いので数えるだけ）。

import { canon, dumps, maskEvent } from "./check_ps.js";

const stat = (a) => {
  if (!a.length) return null;
  const b = [...a].sort((x, y) => x - y);
  const q = (p) => b[Math.min(b.length - 1, Math.floor(p * b.length))];
  return { n: a.length, mean: +(a.reduce((s, x) => s + x, 0) / a.length).toFixed(3), median: +q(0.5).toFixed(3),
    p95: +q(0.95).toFixed(3), max: +b[b.length - 1].toFixed(3) };
};

function qDiff(a, b) {
  if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return Infinity;
  let m = 0;
  for (let i = 0; i < a.length; i++) m = Math.max(m, Math.abs(a[i] - b[i]));
  return m;
}

/** 記録の q_values（合法手だけ）でいちばん高い手と 2 番目の差 */
function topGap(q) {
  if (!q || q.length < 2) return Infinity;
  const s = [...q].sort((x, y) => y - x);
  return s[0] - s[1];
}

export async function runBotCheck(core, infer, getJson, { seeds, log = () => {}, maxReport = 30 }) {
  const st = { games: 0, events: 0, bot_calls: 0, decisions: 0, same_action: 0, same_mask: 0, same_meta: 0,
    kan_select: 0, kan_same: 0, q_max_diff: 0, q_over_1e3: 0, unrecorded_replies: 0, missing: 0,
    near_ties: 0, mismatches: [], timings: {} };
  const tm = { encode: [], infer: [], finish: [], total: [], infer2: [], no_eval: [] };
  const bad = (what, info) => { if (st.mismatches.length < maxReport) st.mismatches.push({ what, ...info }); };

  for (const seed of seeds) {
    const game = await getJson(`logs/selfplay/selfplay_${seed}.json`);
    const dec = new Map(game.decisions.map((d) => [d.i + ":" + d.seat, d]));
    const bots = [0, 1, 2, 3].map((s) => core.botNew(s));
    for (let i = 0; i < game.events.length; i++) {
      const ev = game.events[i];
      st.events++;
      for (let seat = 0; seat < 4; seat++) {
        const t0 = performance.now();
        const reply = await core.botReact(bots[seat], dumps(maskEvent(ev, seat)), infer);
        const total = performance.now() - t0;
        st.bot_calls++;
        const t = core.lastTimings;
        if (t && t.n > 0) {
          tm.encode.push(t.encode_ms); tm.finish.push(t.finish_ms); tm.total.push(total);
          (t.n === 2 ? tm.infer2 : tm.infer).push(t.infer_ms);
        } else {
          tm.no_eval.push(total);
        }
        const obj = JSON.parse(reply);
        const meta = obj.meta || {};
        const hasEval = Array.isArray(meta.q_values);
        const d = dec.get(i + ":" + seat);
        if (!d) { if (hasEval) st.unrecorded_replies++; continue; }
        st.decisions++;
        const where = { seed, i, seat, type: ev.type };
        if (!hasEval) { st.missing++; bad("no evaluation", { ...where, reply }); continue; }
        const action = { ...obj }; delete action.meta;
        if (canon(action) === canon(d.reaction)) st.same_action++;
        else bad("action", { ...where, got: action, want: d.reaction, q_got: meta.q_values, q_want: d.meta.q_values,
          mask: meta.mask_bits });
        if (meta.mask_bits === d.meta.mask_bits) st.same_mask++;
        else bad("mask_bits", { ...where, got: meta.mask_bits, want: d.meta.mask_bits });
        const qd = qDiff(meta.q_values, d.meta.q_values);
        st.q_max_diff = Math.max(st.q_max_diff, qd);
        if (qd > 1e-3) { st.q_over_1e3++; bad("q_values", { ...where, diff: qd }); }
        if (topGap(d.meta.q_values) < 1e-3) st.near_ties++;
        const keys = ["is_greedy", "shanten", "at_furiten", "batch_size"];
        const keySet = (m) => Object.keys(m || {}).sort().join(",");
        const sameKeys = keySet(meta) === keySet(d.meta) &&
          keySet(meta.kan_select) === keySet(d.meta.kan_select);
        if (sameKeys && keys.every((k) => meta[k] === d.meta[k])) st.same_meta++;
        else bad("meta", { ...where, got: Object.fromEntries(keys.map((k) => [k, meta[k]])),
          want: Object.fromEntries(keys.map((k) => [k, d.meta[k]])), keys_got: keySet(meta), keys_want: keySet(d.meta) });
        if (d.meta.kan_select || meta.kan_select) {
          st.kan_select++;
          const a = meta.kan_select || {}, b = d.meta.kan_select || {};
          const kd = qDiff(a.q_values, b.q_values);
          st.q_max_diff = Math.max(st.q_max_diff, kd);
          const ok = a.mask_bits === b.mask_bits && kd <= 1e-3 && a.is_greedy === b.is_greedy &&
            a.shanten === b.shanten && a.at_furiten === b.at_furiten;
          if (ok) st.kan_same++; else bad("kan_select", { ...where, got: a, want: b });
        }
      }
    }
    bots.forEach((b) => core.botFree(b));
    st.games++;
    log(`bot seed=${seed}: decisions ${st.decisions}, same ${st.same_action}, mismatches ${st.mismatches.length}`);
  }
  for (const k of Object.keys(tm)) st.timings[k + "_ms"] = stat(tm[k]);
  st.all_ok = st.decisions > 0 && st.same_action === st.decisions && st.same_mask === st.decisions &&
    st.same_meta === st.decisions && st.kan_same === st.kan_select && st.missing === 0 && st.q_over_1e3 === 0;
  return st;
}
