// 確かめ 1: 写し（mjcore.wasm）の PlayerState を、本物の libriichi の答え（gen_expected.py が作った物）と突き合わせる。
// ブラウザでも Node でも動く（crypto.subtle と fetch が要る）。呼び方は run_checks.py と check.html を見る。
//
// 比べる物（通知 1 つごと、4 席、見え方 2 通り）:
//   ActionCandidate の 12 個と target_actor / getter とメソッド 23 個（snapshot）/
//   何かできる時: encode_obs(4,false) の合法手と局面の数字（SHA-256）/ 槓の時: encode_obs(4,true) も /
//   validate_reaction に決まった手を渡した時に通るか

const CANS_FIELDS = ["can_discard", "can_chi_low", "can_chi_mid", "can_chi_high", "can_pon", "can_daiminkan",
  "can_kakan", "can_ankan", "can_riichi", "can_tsumo_agari", "can_ron_agari", "can_ryukyoku"];
export const IN_GAME = new Set(["start_kyoku", "tsumo", "dahai", "chi", "pon", "daiminkan", "ankan", "kakan", "dora",
  "reach", "reach_accepted"]);

/** mjcoach.table.mask_event と同じ（席 seat に見せる形。他人の配牌とツモ牌を隠す） */
export function maskEvent(ev, seat) {
  if (ev.type === "start_kyoku") {
    return { ...ev, tehais: ev.tehais.map((h, i) => (i === seat ? h : Array(13).fill("?"))) };
  }
  if (ev.type === "tsumo" && ev.actor !== seat) return { type: "tsumo", actor: ev.actor, pai: "?" };
  return ev;
}

/** Python の json.dumps(ev, ensure_ascii=False, separators=(",", ":")) と同じ（キーの順は元のまま） */
export const dumps = (ev) => JSON.stringify(ev);

/** キーを並べた JSON（Python の json.dumps(sort_keys=True, separators=(",", ":")) と同じ。整数・真偽・文字列・null だけ） */
export function canon(v) {
  if (Array.isArray(v)) return "[" + v.map(canon).join(",") + "]";
  if (v !== null && typeof v === "object") {
    return "{" + Object.keys(v).sort().map((k) => JSON.stringify(k) + ":" + canon(v[k])).join(",") + "}";
  }
  return JSON.stringify(v);
}

const hex = (buf) => Array.from(new Uint8Array(buf), (b) => b.toString(16).padStart(2, "0")).join("");
export async function sha256(bytes) { return hex(await crypto.subtle.digest("SHA-256", bytes)); }

export function maskBits(mask) {
  let bits = 0;
  for (let i = 0; i < mask.length; i++) if (mask[i]) bits += 2 ** i;
  return bits;
}

function cansStr(c) {
  return CANS_FIELDS.map((f) => (c[f] ? "1" : "0")).join("") + "|" + c.target_actor;
}

function probes(core, id, seat, cans, decision) {
  const out = [
    { type: "none" },
    { type: "hora", actor: seat, target: seat },
    { type: "hora", actor: seat, target: cans.target_actor },
    { type: "reach", actor: seat },
    { type: "ryukyoku" },
    { type: "dahai", actor: seat, pai: "1m", tsumogiri: false },
    { type: "dahai", actor: (seat + 1) % 4, pai: "1m", tsumogiri: false },
  ];
  const t = core.psCall(id, "last_self_tsumo");
  out.push({ type: "dahai", actor: seat, pai: t || "9s", tsumogiri: true });
  for (const k of core.psCall(id, "ankan_candidates")) out.push({ type: "ankan", actor: seat, consumed: [k, k, k, k] });
  for (const k of core.psCall(id, "kakan_candidates")) out.push({ type: "kakan", actor: seat, pai: k, consumed: [k, k, k] });
  if (decision) out.push(decision.reaction);
  return out;
}

function probeResult(core, id, list) {
  let s = "";
  for (const r of list) {
    try { core.psCall(id, "validate_reaction", dumps(r)); s += "1"; } catch (e) {
      if (e.name !== "MjCoreError") throw e;
      s += "0";
    }
  }
  return s;
}

/**
 * @param core loadMjCore の戻り値
 * @param {(path: string) => Promise<any>} getJson プロジェクトのフォルダからの相対パスで JSON を読む
 * @param {{seeds: number[], log?: (s: string) => void, maxReport?: number}} opts
 */
export async function runPsCheck(core, getJson, { seeds, log = () => {}, maxReport = 20 }) {
  const st = { games: 0, records: 0, act: 0, kan: 0, cans_ok: 0, snap_ok: 0, mask_ok: 0, obs_ok: 0, kmask_ok: 0,
    kobs_ok: 0, probe_ok: 0, probes: 0, errors: 0, mismatches: [], ms: {} };
  const tm = { update: 0, snapshot: 0, encode: 0, encode_kan: 0, hash: 0, probes: 0 };
  const bad = (what, info) => {
    if (st.mismatches.length < maxReport) st.mismatches.push({ what, ...info });
  };
  for (const seed of seeds) {
    const game = await getJson(`logs/selfplay/selfplay_${seed}.json`);
    const exp = await getJson(`_cache/mjcore-check/expected/ps_${seed}.json`);
    const events = game.events;
    const dec = new Map(game.decisions.map((d) => [d.i + ":" + d.seat, d]));
    for (const view of ["masked", "full"]) {
      for (let seat = 0; seat < 4; seat++) {
        const recs = exp[view][seat];
        let id = view === "masked" ? core.psNew(seat) : -1;
        let r = 0;
        for (let i = 0; i < events.length; i++) {
          const ev = events[i];
          let line;
          if (view === "masked") {
            line = dumps(maskEvent(ev, seat));
          } else {
            if (ev.type === "start_kyoku") { if (id >= 0) core.psFree(id); id = core.psNew(seat); }
            if (!IN_GAME.has(ev.type) || id < 0) continue;
            line = dumps(ev);
          }
          const e = recs[r++];
          const where = { seed, view, seat, i };
          if (!e || e[0] !== i) { bad("record order", { ...where, expected: e && e[0] }); st.errors++; continue; }
          st.records++;
          let t = performance.now();
          let cans;
          try { cans = core.psUpdate(id, line); } catch (ex) { st.errors++; bad("update error", { ...where, error: String(ex) }); continue; }
          tm.update += performance.now() - t;
          const cs = cansStr(cans);
          if (cs === e[1]) st.cans_ok++; else bad("cans", { ...where, got: cs, want: e[1] });
          t = performance.now();
          const snap = core.psCall(id, "snapshot");
          tm.snapshot += performance.now() - t;
          t = performance.now();
          const sh = (await sha256(new TextEncoder().encode(canon(snap)))).slice(0, 16);
          tm.hash += performance.now() - t;
          if (sh === e[2]) st.snap_ok++; else bad("snapshot", { ...where, got: snap });
          const canAct = cans.can_act;
          if (canAct !== (e[3] !== null)) bad("can_act", { ...where, got: canAct });
          if (!canAct) continue;
          st.act++;
          t = performance.now();
          const { obs, mask } = core.psEncode(id, 4, false);
          tm.encode += performance.now() - t;
          if (maskBits(mask) === e[3]) st.mask_ok++; else bad("mask", { ...where, got: maskBits(mask), want: e[3] });
          t = performance.now();
          const oh = (await sha256(obs)).slice(0, 32);
          tm.hash += performance.now() - t;
          if (oh === e[4]) st.obs_ok++; else bad("obs", { ...where });
          if (e[5] !== null || cans.can_ankan || cans.can_kakan) {
            st.kan++;
            t = performance.now();
            const k = core.psEncode(id, 4, true);
            tm.encode_kan += performance.now() - t;
            if (maskBits(k.mask) === e[5]) st.kmask_ok++; else bad("kan mask", { ...where, got: maskBits(k.mask), want: e[5] });
            if ((await sha256(k.obs)).slice(0, 32) === e[6]) st.kobs_ok++; else bad("kan obs", { ...where });
          }
          t = performance.now();
          const pr = probeResult(core, id, probes(core, id, seat, cans, dec.get(i + ":" + seat)));
          tm.probes += performance.now() - t;
          st.probes += pr.length;
          if (pr === e[7]) st.probe_ok++; else bad("validate_reaction", { ...where, got: pr, want: e[7] });
        }
        if (id >= 0) core.psFree(id);
        if (r !== recs.length) { st.errors++; bad("record count", { seed, view, seat, got: r, want: recs.length }); }
      }
    }
    st.games++;
    log(`ps seed=${seed}: records ${st.records}, mismatches ${st.mismatches.length}`);
  }
  for (const k of Object.keys(tm)) st.ms[k] = +tm[k].toFixed(1);
  st.ms.update_per_event_us = +(tm.update * 1000 / Math.max(1, st.records)).toFixed(2);
  st.ms.encode_per_obs_ms = +(tm.encode / Math.max(1, st.act)).toFixed(3);
  st.all_ok = st.errors === 0 && st.cans_ok === st.records && st.snap_ok === st.records && st.mask_ok === st.act &&
    st.obs_ok === st.act && st.kmask_ok === st.kan && st.kobs_ok === st.kan && st.probe_ok === st.act;
  return st;
}
