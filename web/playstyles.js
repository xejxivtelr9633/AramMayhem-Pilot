"use strict";

// The lock belongs to the current hero on the local service. Never replay it
// from localStorage after changing heroes, matches or connections.
(() => {
  const panel = $("style-panel"), list = $("style-options");
  let pending = false, last = "";
  function paintStyles() {
    const current = state?.style;
    panel.hidden = !(current?.choices?.length && state?.champion?.id === current.champion_id);
    if (panel.hidden) { last = ""; return; }
    const core = state.build?.slots.filter(row=>row.locked).map(row=>row.name);
    const fingerprint = JSON.stringify([current,core]);
    if (last === fingerprint) return;
    last = fingerprint;
    const selected = current.locked ? current.id : "auto";
    const focused = list.contains(document.activeElement) ? document.activeElement.dataset.style : null;
    const options = [{id:"auto", name:current.locked?"解除锁定":"自动判断"}, ...current.choices];
    list.replaceChildren(...options.map(option => {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.style = option.id;
      button.dataset.ticket = current.ticket;
      button.disabled = pending;
      const active = selected === option.id;
      button.setAttribute("aria-pressed", String(active));
      button.textContent = option.name;
      if (active && current.locked) button.insertAdjacentHTML("afterbegin",icon("lock",13));
      if (option.id === "auto") {
        button.title = "跟随已购成装和已选海克斯自动调整";
      } else {
        button.title = (active ? "本局已锁定" : "点击锁定") + " · " + option.core.join(" → ");
        button.setAttribute("aria-label", (active ? "已锁定" : "锁定") + option.name + "，" + option.core.join("、"));
      }
      return button;
    }));
    if (focused) Array.from(list.children).find(b => b.dataset.style === focused)?.focus({preventScroll:true});
    const mode = current.choices.find(option => option.id === current.id);
    const status = $("style-status");
    const label = document.createElement("b");
    label.textContent = current.locked ? "已锁定" : current.name;
    status.replaceChildren(label, document.createTextNode(" · " +
      (current.locked && mode ? (core?.length ? core : mode.core).join(" → ") : current.reason)));
    status.title = current.locked ? "仅本局当前英雄生效，保留已购装备并按敌方阵容调整" :
      "点击任意流派即可锁定，换英雄或对局结束后重置";
    const picks = $("style-picks");
    picks.hidden = !current.suggestions?.length;
    if (picks.hidden) return;
    picks.replaceChildren(document.createTextNode(state.champion.name + " · 强化参考"));
    for (const row of current.suggestions) {
      const card = document.createElement("span");
      card.textContent = row.name + " ";
      const points = document.createElement("b");
      points.textContent = row.value + "分";
      card.append(points);
      picks.append(card);
    }
  }
  document.addEventListener("pilot-state", paintStyles);
  list.addEventListener("click", async event => {
    const button = event.target.closest("button[data-style]");
    if (!button || pending || !button.isConnected || button.getAttribute("aria-pressed") === "true" ||
        button.dataset.ticket !== state.style?.ticket) return;
    const {style, ticket} = button.dataset;
    pending = true;
    for (const b of list.children) b.disabled = true;
    try {
      accept(await panelPost("playstyle",{champion_id:Number(state.style.champion_id), style, ticket}));
      if (state.style?.ticket === ticket) {
        toast(style === "auto" ? "已恢复自动判断" : state.champion.name + " · 已锁定" + state.style.name);
      }
    } catch (err) {
      toast(err instanceof TypeError ? "暂时无法连接本地助手" : err.message);
    } finally {
      pending = false;
      for (const b of list.children) b.disabled = false;
    }
  });
})();
