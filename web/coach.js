"use strict";
(() => {
  const scenes = {GAME_START:"开局部署", SHOP_UPDATE:"阵亡回购", AUGMENT_TIEBREAK:"符文抉择"};
  let status = "";
  try { $("auto-open").checked = localStorage.getItem("coach-auto-open") !== "off"; }
  catch { $("auto-open").checked = true; }
  $("auto-open").onchange = () => {
    try { localStorage.setItem("coach-auto-open", $("auto-open").checked ? "on" : "off"); }
    catch { /* The switch remains usable when browser storage is disabled. */ }
  };
  function render(s) {
    const data = s?.coach || {};
    const enabled = data.enabled && data.configured;
    const busy = data.status === "streaming";
    $("ask").hidden = !enabled || !s?.build?.champion;
    $("ask").disabled = busy;
    $("agreement").hidden = !data.consensus;
    $("coach-status").textContent = !data.enabled ? "未开启" : !data.configured ? "待配置" :
      busy ? "正在分析…" : data.status === "fallback" ? "本地建议" : scenes[data.scene] || "已就绪";
    if (busy && status !== data.status && $("auto-open").checked) $("coach").open = true;
    status = data.status;
    const hint = !data.enabled ? "默认关闭。开启后可在开局、阵亡回购时获取建议，或手动比较符文。" :
      !data.configured ? "尚未配置服务连接，请检查参谋设置。" :
      busy ? "正在分析阵容与装备…" : "已就绪，等待下一次对局事件。";
    const lines = [];
    if (data.outdated) lines.push('<p class="caption">装备状态已变化，已更新为本地推荐。</p>');
    else if (data.fallback) lines.push('<p class="caption">参谋暂不可用或出装未通过校验，沿用本地推荐。</p>');
    if (data.item) lines.push(`<p>建议装备 <b>${escapeHTML(data.item)}</b></p>`);
    if (data.augment) lines.push(`<p>建议符文 <b>${escapeHTML(data.augment)}</b></p>`);
    (data.advice || []).forEach(line=>lines.push(`<p>${escapeHTML(line)}</p>`));
    const markup = lines.join("") || `<p class="caption">${hint}</p>`;
    if ($("advice").innerHTML !== markup) $("advice").innerHTML = markup;
  }
  document.addEventListener("pilot-state",e=>render(e.detail));
  render(state);
  document.querySelectorAll("[data-close]").forEach(el=>el.onclick = ()=>el.closest("dialog").close());
  $("ask").onclick = () => {
    const available = catalog.filter(c=>!state.selected.includes(c.id));
    $("options").innerHTML = available.map(c=>`<option value="${escapeHTML(c.name)}">${c.initials}</option>`).join("");
    $("choices").innerHTML = [0,1,2,3].map(index=>{
      const group = state.detected?.[index];
      const name = group?.length === 1 && !state.selected.includes(group[0]) ? byID[group[0]]?.name : "";
      return `<input list="options" value="${escapeHTML(name)}" placeholder="候选符文 ${index+1}${index>=2?"（可选）":""}" aria-label="候选符文 ${index+1}">`;
    }).join("");
    $("compare").showModal();
  };
  $("tiebreak").onclick = () => {
    const names = [...$("choices").querySelectorAll("input")].map(e=>e.value.trim()).filter(Boolean);
    const ids = names.map(name => catalog.find(c=>c.name===name)?.id);
    if (ids.some(k=>!k || state.selected.includes(k)) || ids.length<2 || new Set(ids).size!==ids.length) {
      $("choices").querySelector("input").setCustomValidity("请选择至少两个不同的未锁定符文");
      $("choices").querySelector("input").reportValidity();
      $("choices").querySelector("input").setCustomValidity("");
      return;
    }
    $("compare").close();
    $("coach").open = true;
    action("coach/tiebreak",{ids:ids.map(Number)});
  };
})();
