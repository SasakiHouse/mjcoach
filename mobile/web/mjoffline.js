// スマホ単体版: オフラインの準備（サービスワーカー sw.js の登録）と、その様子の表示。
// 配る形の index.html（scripts/build_mobile.py が作る）だけが読み込む。PC 版は読み込まない。
//
// 表示は画面の左上の小さい 1 行（#offline-note）。準備中は出したまま、終わった後の知らせは数秒で消える
// （左上の局の表示に重なり続けないように）。今の様子は window.MJ_OFFLINE でも読める。
//   準備中…  12 / 60      ファイルをこの端末にしまっている途中
//   オフラインで使えます   しまい終わった（電波が無くても開ける）
//   新しい版があります…    新しい版をしまい終わった。アプリを閉じて開き直すと切り替わる
//   オフラインにできません この開き方（http・プライベートブラウズなど）ではしまえない
(() => {
  const note = document.createElement("div");
  note.id = "offline-note";
  note.style.cssText = "position:fixed;left:calc(env(safe-area-inset-left, 0px) + 8px);top:calc(env(safe-area-inset-top, 0px) + 4px);" +
    "z-index:60;font-size:10.5px;line-height:1.3;color:#93a1b5;background:rgba(10,15,22,.72);padding:2px 8px;border-radius:999px;" +
    "pointer-events:none;transition:opacity .6s";
  const show = (text, fade) => {
    note.textContent = text;
    note.dataset.state = text;
    note.style.opacity = "1";
    clearTimeout(show.t);
    if (fade) show.t = setTimeout(() => { note.style.opacity = "0"; }, fade);
  };
  const mount = () => document.body.appendChild(note);
  if (document.body) mount(); else addEventListener("DOMContentLoaded", mount);

  window.MJ_OFFLINE = { state: "starting", version: null, error: null };
  const set = (state, extra) => Object.assign(window.MJ_OFFLINE, { state }, extra || {});

  if (!("serviceWorker" in navigator)) {
    set("unsupported");
    show(location.protocol === "http:" && location.hostname !== "localhost" && location.hostname !== "127.0.0.1"
      ? "オフラインにできません（https で開いてください）" : "オフラインにできません（この開き方では保存できません）", 12000);
    return;
  }
  const hadController = !!navigator.serviceWorker.controller;
  navigator.serviceWorker.addEventListener("message", (e) => {
    const d = e.data || {};
    if (d.type === "sw-progress") {
      set(hadController ? "updating" : "installing", { done: d.done, total: d.total });
      show(`${hadController ? "新しい版を準備中" : "オフラインの準備中"}…  ${d.done} / ${d.total}`);
    } else if (d.type === "sw-installed") {
      set(hadController ? "update-ready" : "installed", { version: d.version, fetched: d.fetched, copied: d.copied });
      if (hadController) show("新しい版があります。アプリを閉じて開き直すと入ります", 12000);
    } else if (d.type === "sw-active") {
      if (window.MJ_OFFLINE.state === "update-ready") return;
      set("ready", { version: d.version });
      show("オフラインで使えます", 6000);
    }
  });
  navigator.serviceWorker.register("sw.js").then((reg) => {
    if (reg.waiting && navigator.serviceWorker.controller) {
      set("update-ready");
      show("新しい版があります。アプリを閉じて開き直すと入ります", 12000);
    }
    return navigator.serviceWorker.ready;
  }).then((reg) => {
    if (reg.active) reg.active.postMessage({ type: "sw-version" });
  }).catch((err) => {
    set("failed", { error: String(err) });
    show("オフラインの準備に失敗しました（電波のある所で開き直してください）", 12000);
  });
  // しまった物を、端末の空きが減った時に勝手に消されにくくする（断られても動きは同じ）
  if (navigator.storage && navigator.storage.persist) navigator.storage.persist().catch(() => {});
})();
