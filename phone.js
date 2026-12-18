/* スマホ（横向き）用の足し物。PC の画面では何もしない。

   やること:
     1. html に phone の印を付ける（見た目は phone.css。印が無ければ PC の画面のまま）
     2. コーチの欄（#side）を右から出る引き出しにする。悪手で止まった時は自動で開く
     3. 右上に小さい評価のカード（#mini-coach）を出す。中身は #review-box のカードから写す
     4. 手牌は 1 回押すと選ぶ（持ち上がる・待ちと同じ牌が出る）、もう 1 回で切る
        1 回で切る方がよければ localStorage の mj.tap1 を "1" に（設定の画面にはまだ出していない）

   印が付く条件: 指で触る画面（pointer: coarse）で、横向き・高さ 540px 以下。
                 縦に持った時（幅 540px 以下）は phone-portrait の印も付く（phone.css が画面ごと 90 度回して、横向きの並びで出す）。
   試す時: アドレスに ?phone=1 を付けると PC のブラウザでもスマホの並びになる（?phone=0 で切る）。
   app.js は変えていない。app.js の mouseenter / mouseleave / click の受け口をそのまま使う。 */
(function () {
  "use strict";
  const root = document.documentElement;
  const q = new URLSearchParams(location.search).get("phone");
  const mqLand = matchMedia("(pointer: coarse) and (orientation: landscape) and (max-height: 540px)");
  const mqPort = matchMedia("(pointer: coarse) and (orientation: portrait) and (max-width: 540px)");
  const isPhone = () => root.classList.contains("phone");

  function applyMode() {
    const port = q !== "1" && q !== "0" && mqPort.matches;
    const on = q === "1" || (q !== "0" && (mqLand.matches || port));
    root.classList.toggle("phone", on);
    root.classList.toggle("phone-portrait", port);
    if (!on) root.classList.remove("side-open");
    statusBarFallback(port);
  }
  // 縦に持った時、iPhone のホーム画面のアプリは時計と電池の帯の下まで画面を敷く。phone.css は帯の高さ（env の
  // safe-area-inset-top）の分だけ画面を下げるが、iPhone がその高さを教えてくれない時（0 が返る時）のために予備の値を入れる。
  // ホーム画面のアプリ（navigator.standalone。iPhone にしか無い）の時だけ。高さを教えてくれていれば何もしない
  function statusBarFallback(port) {
    let v = "";
    if (port && navigator.standalone === true && document.body) {
      const probe = document.createElement("div");
      probe.style.cssText = "position:fixed;left:0;top:0;width:0;height:0;visibility:hidden;padding-top:env(safe-area-inset-top,0px)";
      document.body.append(probe);
      const told = parseFloat(getComputedStyle(probe).paddingTop) || 0;
      probe.remove();
      if (told < 20) v = (screen.height / screen.width > 2 ? 54 : 20) + "px";   // 縦に長い機種は切り欠きの分、それ以外は帯だけ
    }
    if (v) root.style.setProperty("--pst-min", v); else root.style.removeProperty("--pst-min");
  }
  applyMode();
  mqLand.addEventListener("change", applyMode);
  mqPort.addEventListener("change", applyMode);

  // ---------------------------------------------------------------- 引き出し
  let autoOpened = false;   // 悪手で自動で開いた時だけ、OK の後に自動で閉じる
  function openSide(byAuto) { if (!isPhone()) return; autoOpened = !!byAuto; root.classList.add("side-open"); }
  function closeSide() { autoOpened = false; root.classList.remove("side-open"); }

  function init() {
    const hud = document.getElementById("hud");
    const side = document.getElementById("side");
    const app = document.getElementById("app");
    const coachTab = document.getElementById("tab-coach");
    if (!hud || !side || !app || !coachTab) return;
    statusBarFallback(root.classList.contains("phone-portrait"));   // 最初の applyMode は body ができる前に動く事がある

    const mini = document.createElement("div");
    mini.id = "mini-coach";
    const body = document.createElement("div"); body.className = "body";
    mini.append(body);
    hud.append(mini);
    // カードを押した時: ▸（とその周り）なら大きい欄（引き出し）を開く。候補の所なら 2・3 番目を出す／隠す
    // （利用者の指定、2026-12-13）。候補が出ていない時は、どこを押しても引き出しを開く。隠したかどうかは次も覚えておく
    mini.classList.toggle("fold", localStorage.getItem("mj.miniFold") === "1");
    mini.addEventListener("click", (e) => {
      const more = mini.querySelector(".more");
      let onMore = !!(e.target.closest && e.target.closest(".more"));
      if (!onMore && more) {   // ▸ は小さいので、周り 12px も ▸ として受ける
        const r = more.getBoundingClientRect(), pad = 12;
        onMore = e.clientX >= r.left - pad && e.clientX <= r.right + pad && e.clientY >= r.top - pad && e.clientY <= r.bottom + pad;
      }
      if (onMore || !mini.querySelector("ol.cands li:nth-child(2)")) { openSide(false); return; }
      const fold = !mini.classList.contains("fold");
      mini.classList.toggle("fold", fold);
      localStorage.setItem("mj.miniFold", fold ? "1" : "0");
    });
    // 悪手で止まっていて引き出しを閉じている時の OK（引き出しの中の OK を押すだけ）
    const miniOk = document.createElement("button"); miniOk.id = "mini-ok"; miniOk.className = "primary"; miniOk.textContent = "OK（続ける）";
    hud.append(miniOk);
    miniOk.addEventListener("click", () => { const ok = document.getElementById("btn-review-ok"); if (ok) ok.click(); });

    const scrim = document.createElement("div"); scrim.id = "side-scrim";
    app.append(scrim);
    scrim.addEventListener("click", closeSide);

    const close = document.createElement("button"); close.id = "side-close"; close.textContent = "閉じる ✕";
    side.querySelector("header").append(close);
    close.addEventListener("click", closeSide);

    // 牌譜の見直し中: 引き出しを閉じたまま局面を送るボタン（引き出しの中の同じボタンを押すだけ）
    const nav = document.createElement("div"); nav.id = "mini-nav";
    [["≪ 判断", "v-prev-mine"], ["◀", "v-prev"], ["▶", "v-next"], ["判断 ≫", "v-next-mine"]].forEach(([label, id]) => {
      const b = document.createElement("button"); b.textContent = label;
      b.addEventListener("click", () => { const t = document.getElementById(id); if (t) t.click(); });
      nav.append(b);
    });
    hud.append(nav);

    // 右上のカードの中身を、コーチの欄のカードから写す
    function refreshMini() {
      body.replaceChildren();
      const hint = document.getElementById("hint-box");
      if (hint && !hint.hidden) {
        const a = hint.querySelector(".act");
        if (a) {
          const sub = document.createElement("div"); sub.className = "sub"; sub.textContent = "ヒント";
          const c = a.cloneNode(true); shortQ(c);
          body.append(sub, c);
        }
      }
      // 牌譜の見直し中（上に帯が出ている時）は、その局面の評価のカードを写す
      const banner = document.getElementById("banner");
      const viewing = banner && !banner.hidden;
      nav.classList.toggle("on", !!viewing);
      const card = document.querySelector(viewing ? "#v-review .card" : "#review-box .card");
      mini.classList.toggle("bad", !!card && card.classList.contains("bad"));
      // 悪手で止まっている時: 引き出しを閉じていても続けられるように、右下に OK を出す
      miniOk.classList.toggle("on", !viewing && !!document.getElementById("btn-review-ok"));
      const more = () => { const m = document.createElement("span"); m.className = "more"; m.textContent = "▸"; return m; };
      if (!card) {
        if (!body.childNodes.length) {
          const p = document.createElement("div"); p.className = "verdict";
          const a = document.createElement("span"); a.className = "sub"; a.textContent = "コーチ（打つと評価）";
          p.append(a, more());
          body.append(p);
        }
        return;
      }
      const v = card.querySelector(".verdict");
      if (v) {
        const c = v.cloneNode(true);
        const last = c.lastElementChild;
        if (last && !last.classList.contains("tag")) {
          last.textContent = last.textContent.replace("（指摘なし）", "").replace("評価値の差", "差").replace("Miai と同じ手", "同じ手");
        }
        c.append(more());
        body.append(c);
      }
      const ol = card.querySelector("ol.cands");
      if (ol) { const c = ol.cloneNode(true); shortQ(c); body.append(c); }
    }
    function shortQ(node) {
      const list = node.matches && node.matches(".q") ? [node] : node.querySelectorAll(".q");
      list.forEach((e) => { e.textContent = e.textContent.replace("評価値 ", ""); });
    }

    let pending = false;
    let hadOk = false;
    function onCoachChange() {
      if (pending) return;
      pending = true;
      requestAnimationFrame(() => {
        pending = false;
        refreshMini();
        // 悪手で止まった（OK のボタンが新しく出た）時は、引き出しを自動で開く。OK の後は自動で閉じる。
        // 「新しく出た時」だけにする: 自分で閉じた後や牌譜の見直し中に、勝手に開き直さないように
        const ok = !!document.getElementById("btn-review-ok");
        const banner = document.getElementById("banner");
        const viewing = banner && !banner.hidden;
        if (ok && !hadOk && !viewing && isPhone() && !root.classList.contains("side-open")) openSide(true);
        else if (!ok && autoOpened) closeSide();
        hadOk = ok;
      });
    }
    const watch = { childList: true, subtree: true, attributes: true, attributeFilter: ["hidden"] };
    const mo = new MutationObserver(onCoachChange);
    mo.observe(coachTab, watch);
    ["v-review", "banner"].forEach((id) => { const n = document.getElementById(id); if (n) mo.observe(n, watch); });
    refreshMini();

    // 牌譜・設定のタブに切り替わった時（結果の窓の「牌譜を見る」など）は、引き出しを開く
    ["tab-games", "tab-settings"].forEach((id) => {
      const t = document.getElementById(id);
      if (!t) return;
      // 「切り替わった時」だけ開く（見直し中に局面を送るたびに class が書き直されるので、前の状態と比べる）
      let wasOn = t.classList.contains("on");
      new MutationObserver(() => {
        const on = t.classList.contains("on");
        if (on && !wasOn && isPhone() && !root.classList.contains("side-open")) openSide(false);
        wasOn = on;
      }).observe(t, { attributes: true, attributeFilter: ["class"] });
    });

    // ---------------------------------------------------------------- 手牌: 1 回目で選ぶ、2 回目で切る
    const seat = document.getElementById("myseat");
    const stage = document.getElementById("stage");
    const oneTap = () => localStorage.getItem("mj.tap1") === "1";
    const tileOf = (e) => (e.target && e.target.closest ? e.target.closest("#myseat .hand .tile") : null);
    // 選んだ牌は覚えておく（sel）。手牌は画面の描き直しのたびに作り直されるので、覚えていないと相手が牌を捨てるたびに
    // 選んだ牌が下がってしまう（利用者の指摘 12-13「勝手に選んでた牌がリセットされるのがうざい」）。
    // 選んだのをやめるのは: 自分で切った時・手牌の外（卓）を押した時・手牌の中身が変わった時（鳴いた・次の局）だけ。
    // 相手の打牌と自分のツモでは、手牌の中身（ツモ牌を除いた並び = sig）は変わらないので、選んだまま。
    let sel = null;   // { pai, tsumo, idx, sig, waitAt }
    const WAIT_MS = 5000;   // 問いを待って切るのは、2 回目を押してからこの間だけ
    const handTiles = () => [...seat.querySelectorAll(".hand .tile[data-pai]")];
    const isTsumo = (t) => t.classList.contains("tsumo");
    const sigOf = (tiles) => tiles.filter((t) => !isTsumo(t)).map((t) => t.dataset.pai).join(",");
    // quiet = 描き直しの後に付け直す時。動き（transition）を付けずに、最初から上がった位置に置く。
    // 付けたままだと、相手が牌を捨てるたびに選んだ牌が「下から上がり直す」（0.09 秒）ので、牌が揺れて見えた
    // （利用者の指摘 12-13「選んでる牌が誰かが打牌するたびに揺れるのがうざい」。毎コマ測ると 12px 動いていた）
    function mark(t, quiet) {
      if (quiet) t.style.transition = "none";
      t.classList.add("sel");
      if (quiet) { void t.offsetWidth; t.style.transition = ""; }   // 上がった位置を先に確定させてから、動きの指定を戻す
      t.dispatchEvent(new MouseEvent("mouseenter"));   // app.js の「乗せた時」（同じ牌を光らせる・待ちを出す）
    }
    function clearSel() {
      sel = null;
      const prev = seat.querySelector(".hand .tile.sel");
      if (prev) { prev.classList.remove("sel"); prev.dispatchEvent(new MouseEvent("mouseleave")); }
    }
    function select(t) {
      clearSel();
      const tiles = handTiles();
      sel = { pai: t.dataset.pai, tsumo: isTsumo(t), idx: tiles.filter((x) => !isTsumo(x)).indexOf(t), sig: sigOf(tiles) };
      mark(t);
    }
    // 手牌が作り直された後: 同じ牌がまだあれば、選んだ印を付け直す
    function restoreSel() {
      if (!sel) return;
      const hand = seat.querySelector(".hand");
      const tiles = handTiles();
      if (!hand || hand.classList.contains("deal") || sigOf(tiles) !== sel.sig) { sel = null; return; }
      const t = sel.tsumo ? tiles.find((x) => isTsumo(x)) : tiles.filter((x) => !isTsumo(x))[sel.idx];
      if (!t || t.dataset.pai !== sel.pai) { sel = null; return; }
      if (!t.classList.contains("sel")) mark(t, true);
      // 問いが届く前に 2 回目を押していた時: 届いた今、切れる牌なら切る。切れない牌なら選んだのをやめる
      if (sel.waitAt) {
        const asked = seat.querySelector(".hand .tile.can, .hand .tile.cannot");
        if (t.classList.contains("can")) {
          const fresh = Date.now() - sel.waitAt < WAIT_MS;
          sel = null;
          if (fresh) t.click();
          else clearSel();
        } else if (asked) clearSel();
      }
    }
    const handRow = seat.querySelector(".handrow");
    if (handRow) new MutationObserver(restoreSel).observe(handRow, { childList: true });
    // 選んだ牌をもう 1 回押した時:
    //   切れる牌（.can = 自分の番で、切ってよい牌）なら、切る（覚えるのをやめて、app.js の click に渡す）。true を返す
    //   切れない時（自分の番ではない・リーチ後で切れない牌など）は、選んだのをやめる（利用者 12-13「自分の番じゃないときに
    //   選んでる牌をもう一度押したら選択がリセットされるようにしてほしい」）。false を返す
    //   ただし自分が切る番（手牌が 3n+2 枚）で、まだ「何を切るか」の問いが届いていない時（.can も .cannot も無い）は、
    //   選んだまま待って、問いが届いたら切る（restoreSel）。問いが届くのが遅いと、2 回目が「自分の番ではない」扱いになり、
    //   切れずに選んだのが外れていた（利用者 12-18「選んでる牌をもう一度選んだ時に捨てられるのではなく選択が解除される時がある」）
    const retap = (t) => {
      if (t.classList.contains("can")) { sel = null; return true; }
      const tiles = handTiles();
      const asked = tiles.some((x) => x.classList.contains("can") || x.classList.contains("cannot"));
      if (!asked && tiles.length % 3 === 2 && sel) { sel.waitAt = Date.now(); return false; }
      clearSel(); return false;
    };
    // 指: touchend で自分で決める。既定の動き（ブラウザが作るマウスの合図と click）は止める。
    // iPhone の Safari は「乗せた時」に画面が変わると最初の 1 回で click を出さないので、任せると回数がずれる
    let startXY = null;
    seat.addEventListener("touchstart", (e) => {
      const t = e.changedTouches[0];
      startXY = tileOf(e) ? [t.clientX, t.clientY] : null;
    }, { passive: true });
    seat.addEventListener("touchend", (e) => {
      if (!isPhone() || !startXY) return;
      const t = tileOf(e);
      const p = e.changedTouches[0];
      const moved = Math.hypot(p.clientX - startXY[0], p.clientY - startXY[1]) > 14;
      startXY = null;
      if (!t) return;
      e.preventDefault();
      if (moved) return;
      if (oneTap()) t.click();
      else if (t.classList.contains("sel")) { if (retap(t)) t.click(); }
      else select(t);
    }, { passive: false });
    // マウス（PC で ?phone=1 を付けて試す時）: 1 回目の click は選ぶだけにして、app.js の click には渡さない
    seat.addEventListener("click", (e) => {
      if (!isPhone() || oneTap()) return;
      const t = tileOf(e);
      if (!t) return;
      if (t.classList.contains("sel")) { if (!retap(t)) e.stopPropagation(); return; }
      e.stopPropagation();
      select(t);
    }, true);
    // 手牌の外（卓）を押したら、選んだのを取り消す。ボタン（パス・鳴き・便利ボタン・右上のカードなど）を押した時は取り消さない
    const KEEP = "button, a, input, select, label, #actions, #toggles, #mini-coach, #mini-ok, #mini-nav, #side, #modal";
    stage.addEventListener("click", (e) => {
      if (isPhone() && !tileOf(e) && !(e.target.closest && e.target.closest(KEEP))) clearSel();
    });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
