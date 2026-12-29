"use strict";
const $ = id => document.getElementById(id);
const paths = {
  move: '<path d="M12 2v20M2 12h20M9 5l3-3 3 3M9 19l3 3 3-3M5 9l-3 3 3 3M19 9l3 3-3 3"/>',
  contrast: '<circle cx="12" cy="12" r="9"/><path d="M12 3a9 9 0 0 1 0 18z" fill="currentColor" stroke="none"/>',
  compact: '<rect x="3" y="4" width="18" height="16" rx="2"/><rect x="12" y="7" width="6" height="5" rx=".5" fill="currentColor"/>',
  pin: '<path d="m15 3 6 6-2 2-1-1-5 5 1 3-1 1-8-8 1-1 3 1 5-5-1-1zM9 15l-6 6"/>',
  settings: '<circle cx="12" cy="12" r="3.25"/><path d="m10 3 4 0 .6 2.2 2.1 1.2 2.2-.6 2 3.5-1.6 1.6v2.2l1.6 1.6-2 3.5-2.2-.6-2.1 1.2L14 21h-4l-.6-2.2-2.1-1.2-2.2.6-2-3.5 1.6-1.6v-2.2L3.1 9.3l2-3.5 2.2.6 2.1-1.2z"/>',
  sync: '<path d="M20 11a8 8 0 0 0-14-5L3 9m0-6v6h6M4 13a8 8 0 0 0 14 5l3-3m0 6v-6h-6"/>',
  sword: '<path d="m4 20 4-4m-3-4 7 7m-5-5L17 4l4-1-1 4-10 10M5 4l4 4m7 7 5 5m-7-1 5-5"/>',
  search: '<circle cx="10.5" cy="10.5" r="7"/><path d="m16 16 5 5"/>',
  hex: '<path d="M12 2 21 7v10l-9 5-9-5V7zM12 7l4 5-4 5-4-5z"/>',
  pulse: '<path d="M2 12h5l3-9 4 18 3-9h5"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  coin: '<ellipse cx="12" cy="7" rx="8" ry="3"/><path d="M4 7v10c0 4 16 4 16 0V7M4 12c0 4 16 4 16 0"/>',
  group: '<circle cx="9" cy="8" r="4"/><path d="M2 21v-2a6 6 0 0 1 6-5h2a6 6 0 0 1 6 5v2m0-16a4 4 0 0 1 0 7m2 3q4 1 4 6"/>',
  swap: '<path d="M3 7h17l-4-4m5 14H4l4 4"/>',
  add: '<path d="M12 5v14M5 12h14"/>',
  cross: '<path d="m6 6 12 12M18 6 6 18"/>',
  crit: '<path d="m13 2-9 12h7l-1 8 10-13h-7z"/>',
  heal: '<path d="M12 21 4 13C-2 6 7 0 12 7c5-7 14-1 8 6zM9 12h6m-3-3v6"/>',
  shield: '<path d="M12 2 3 6v5c0 5 5 9 9 11 4-2 9-6 9-11V6zM12 6v11"/>',
  tank: '<path d="M4 18V4l5 3h6l5-3v14l-5 3v-9l-3 2-3-2v9z"/>',
  alert: '<path d="m12 3 10 17H2zM12 9v4m0 3v.5"/>',
  check: '<path d="m4 12 5 5L20 6"/>',
  lock: '<rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 1 1 8 0v3m-4 5v2"/>',
  forward: '<path d="m9 6 6 6-6 6"/>',
  radio: '<path d="M6 18a9 9 0 0 1 0-12m3 9a5 5 0 0 1 0-6m6 0a5 5 0 0 1 0 6m3-9a9 9 0 0 1 0 12"/><circle cx="12" cy="12" r="1"/>',
};
function icon(key, size = 18) {
  return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[key]}</svg>`;
}
document.querySelectorAll("[data-icon]").forEach(el => el.innerHTML = icon(el.dataset.icon));
const escapeHTML = value => String(value ?? "").replace(/[&<>"']/g, c =>
  ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"})[c]);
const pct = number => number == null ? "暂无" : (number * 100).toFixed(1) + "%";
const clock = s => [Math.floor(s/60), s%60].map(n=>String(n).padStart(2,"0")).join(":");
const samples = n => n >= 10000 ? (n/10000).toFixed(1) + " 万场" : n.toLocaleString("zh-CN") + " 场";
const rarityNames = {Silver:"银色", Gold:"金色", Prismatic:"棱彩"};
const tierNames = {all:"全体", casual:"娱乐", mid:"中分", high:"前 5%"};
const visionIssues = {
  paused: ["识别暂停","切回游戏以继续识别"],
  display: ["检查显示器","请在设置中选择游戏所在的显示器，使用无边框模式"],
  permission: ["无法核对游戏窗口","请检查游戏平台与助手的运行权限是否一致"],
  covered: ["请移开助手","切换到小窗，让至少两张卡的图标和名称露出来"],
  unavailable: ["识别不可用","请检查本地图标和显示器设置"]
};
let state, revision = -1, rarity = "", catalog = [], byID = {}, assets = {};
let catalogKey = "", assetsKey = "", renderedKey = "", pendingKey = "", toastTimer, requestID = 0;
let syncClock, syncDismissed = false;
function setNotice(id, message) {
  $(id).textContent = message || "";
  $(id).hidden = !message;
}
function toast(message) {
  clearTimeout(toastTimer);
  setNotice("toast", message);
  toastTimer = setTimeout(() => setNotice("toast", ""), 3000);
}
function art(table, row, cls = "") {
  const src = assets[table]?.[row.id];
  return src ? `<img alt="" draggable="false" class="${cls}" src="${escapeHTML(src)}">` :
    `<span aria-hidden="true" class="fallback ${cls}">${escapeHTML(row.name?.[0] || "◇")}</span>`;
}
async function jsonAPI(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "请求未完成");
  return data;
}
async function action(path, body, method = "POST") {
  try {
    const packet = await jsonAPI("/api/" + path, {method, headers:{"Content-Type":"application/json"},
      body: body ? JSON.stringify(body) : undefined});
    accept(packet);
  } catch (error) {
    toast(error instanceof TypeError ? "本地服务暂不可用" : error.message);
  }
}
let currentSocket = null, retryTimer;
function disconnect() {
  clearTimeout(retryTimer);
  const socket = currentSocket;
  currentSocket = null;
  if (socket && socket.readyState < WebSocket.CLOSING) socket.close(1000);
}
function connect() {
  if (currentSocket) return;
  const socket = currentSocket = new WebSocket(`ws://${location.host}/ws`);
  socket.onopen = () => {
    if (currentSocket !== socket) return;
    revision = -1;
    ++requestID;
    assetsKey = catalogKey = renderedKey = pendingKey = "";
    setNotice("connection-note", "");
  };
  socket.onmessage = event => {
    if (currentSocket === socket) accept(JSON.parse(event.data));
  };
  socket.onclose = () => {
    if (currentSocket !== socket) return;
    currentSocket = null;
    document.dispatchEvent(new Event("pilot-disconnected"));
    setNotice("connection-note", "连接已中断，正在重连本地服务…");
    retryTimer = setTimeout(connect, 1300);
  };
}
function accept(packet) {
  if (!packet.state || packet.revision <= revision) return;
  const progressOnly = packet.progress_only && state && packet.revision === revision + 1;
  revision = packet.revision;
  const past = state;
  state = packet.state;
  // A dropped or first packet still requires the full render.
  if (progressOnly) { paintSync(); return; }
  if (past?.phase === "IN_GAME" && state.phase === "IN_GAME") {
    const added = (state.auto_ids || []).filter(id=>!past.auto_ids?.includes(id));
    if (added.length) {
      const names = added.map(id=>byID[id]?.name).filter(Boolean);
      const fixed = state.selected.findIndex((id,i)=>added.includes(id) && past.selected?.[i]);
      const label = fixed < 0 ? "已自动记录" : "已校正第 "+(fixed+1)+" 格";
      toast(names.length ? label+" · "+names.join("、") : label+"海克斯");
    }
  }
  if (past?.sync.running && !state.sync.running && !state.sync.failed) toast(state.sync.message);
  if (state.phase !== past?.phase || state.champion?.id !== past?.champion?.id) {
    ++benchRequest;
    benchPreview = null;
    $("search").value = "";
    rarity = "";
    renderedKey = "";
    hideTip();
  }
  paint();
  refreshData();
}
async function refreshData() {
  const nextAssets = state.seq + "-" + state.sync.running;
  const nextCards = state.phase === "IN_GAME" && state.champion ?
    [state.seq, state.champion.id, state.tier].join("-") : "";
  const requested = nextAssets + "/" + nextCards;
  if (pendingKey === requested) return;
  // Switching back before a slower request completes must cancel its result.
  if (pendingKey) { ++requestID; pendingKey = ""; }
  if (nextAssets === assetsKey && nextCards === catalogKey) return;
  pendingKey = requested;
  const token = ++requestID;
  const requestedTier = state.tier;
  const hero = state.champion?.id;
  const getAssets = nextAssets !== assetsKey;
  const getCards = nextCards !== catalogKey;
  try {
    const [images, rows] = await Promise.all([
      getAssets ? jsonAPI("/api/assets") : assets,
      getCards && nextCards ? jsonAPI(`/api/catalog?champion=${hero}&tier=${requestedTier}`) : catalog
    ]);
    if (token !== requestID) return;
    pendingKey = "";
    assetsKey = nextAssets;
    catalogKey = nextCards;
    assets = images;
    catalog = rows;
    byID = Object.fromEntries(rows.map(row => [row.id, row]));
    renderedKey = "";
    paint();
  } catch {
    if (token === requestID) {
      assetsKey = catalogKey = pendingKey = "";
      toast("本地资料暂不可用，正在重试");
      setTimeout(refreshData, 1800);
    }
  }
}
function paintSync() {
  const {running, message, percent, stage, done, total, failed} = state.sync;
  const checking = running && stage === "meta" && done < total;
  if (running) syncDismissed = false;
  const value = Math.min(100, Math.max(0, Number(percent) || 0));
  $("sync").disabled = running;
  $("sync-text").textContent = checking ? "检查中" : running ? "同步 " + value + "%" : "同步数据";
  $("sync-note").hidden = !running && (!failed || syncDismissed);
  $("sync-note").classList.toggle("good", !failed);
  $("sync-note").classList.toggle("checking", checking);
  $("sync-retry").hidden = $("sync-dismiss").hidden = !failed;
  $("sync-cancel").hidden = $("sync-elapsed").hidden = !checking;
  if (checking && !syncClock) {
    const start = performance.now();
    const update = () => {
      $("sync-elapsed").textContent = "已等 " + Math.floor((performance.now() - start) / 1000) + " 秒";
    };
    update();
    syncClock = setInterval(update, 1000);
  } else if (!checking && syncClock) {
    clearInterval(syncClock);
    syncClock = null;
  }
  $("sync-progress").hidden = $("sync-percent").hidden = checking || !running;
  $("sync-progress").value = value;
  $("sync-percent").textContent = value + "%";
  $("sync-stage").textContent = message;
}
$("sync-cancel").onclick = () => action("sync/cancel");
$("sync-retry").onclick = () => action("sync");
$("sync-dismiss").onclick = () => {
  syncDismissed = true;
  $("sync-note").hidden = true;
};
function paintContext() {
  const hero = state.champion, me = state.player;
  $("version").textContent = "数据 " + state.patch;
  $("mock-switch").hidden = !state.mock;
  $("phase").value = state.mock && state.draft?.opening ? "OPENING" : state.phase;
  paintSync();
  setNotice("banner", state.banner);
  for (const key of ["live","lcu"]) {
    $(key).classList.toggle("online", state[key]);
    $(key).title = state[key] ? "已连接" : "等待连接";
    $(key).setAttribute("aria-label", $(key).textContent + $(key).title);
  }
  $("tiers").querySelectorAll("button").forEach(b=>b.setAttribute("aria-pressed",b.dataset.tier===state.tier));
  const titles = {IDLE:"等待客户端", CHAMP_SELECT:"英雄选择", IN_GAME:"正在连接对局", POST_GAME:"对局结束"};
  const portrait = hero ? `<div class="portrait">${art("champions", hero)}
    ${me ? `<b>${me.level}</b>` : ""}</div>` : "";
  const field = hero ? `<h2>${escapeHTML(hero.name)}</h2><span>${escapeHTML(hero.title)}</span>` : `<h2>${titles[state.phase]}</h2>`;
  const stats = me ? `<div class="stats flex items-center gap-4">
    <span>${icon("clock",15)}${clock(me.seconds)}</span>
    <span title="击杀 / 死亡 / 助攻">${icon("sword",15)}${me.kda.join(" / ")}</span>
    <span class="gold">${icon("coin",15)}${me.gold.toLocaleString("zh-CN")}</span>
    ${me.is_dead ? "<b>等待复活</b>" : ""}</div>` : "";
  $("who").innerHTML = `${portrait}<div><div class="hero-name flex items-baseline gap-2.5">${field}</div>${stats}</div>`;
  $("opponents").innerHTML = state.build?.threat.enemies.length ?
    `<span class="caption">敌方</span>` + state.build.threat.enemies.map(e =>
      `<div class="enemy ${e.fed?"fed":""}" title="${escapeHTML(e.name)} · ${e.kda.join("/")}">${art("champions",e)}</div>`).join("") : "";
  $("freshness").textContent = `常规模式 · 数据截至 ${state.snapshot_at.slice(0,10)} · 胜率仅供参考`;
}
let benchPreview = null, benchRequest = 0, swappingID = "";
async function swapHero(button) {
  const id = button.dataset.bench;
  const ticket = button.dataset.swap;
  if (swappingID || !button.isConnected || !ticket || ticket !== state.draft?.ticket ||
      !state.client_options?.quick_swap) return;
  const target = state.draft.bench.find(row=>row.id===id);
  if (!target) return;
  ++benchRequest;
  benchPreview = null;
  swappingID = id;
  paintDraft();
  try {
    const reply = await panelPost("bench/swap",{champion_id:Number(id), ticket});
    accept(reply);
    toast(state.champion?.id===id ? "已换为" + target.name : "换人请求已提交，请查看客户端结果");
  } catch (error) {
    toast(error instanceof TypeError ? "未能确认换人结果，请查看客户端" : error.message);
  } finally {
    swappingID = "";
    if (state.draft) paintDraft();
  }
}
function currentComparison() {
  return benchPreview || state.draft?.comparison;
}
async function previewHero(id) {
  const ticket = ++benchRequest;
  if (benchPreview?.best.id === id) { benchPreview = null; paintDraft(); return; }
  try {
    const view = await jsonAPI("/api/bench/" + id + "/preview");
    if (ticket !== benchRequest || !state.draft) return;
    if (!view.best || view.tier !== state.tier || !state.draft.bench.some(r=>r.id===id)) {
      toast("备选席已更新，请重新选择");
      return;
    }
    benchPreview = view;
    paintDraft();
  } catch { toast("暂时无法预览，请稍后重试"); }
}
function paintOpening(rows) {
  $("opening").hidden = !Array.isArray(rows);
  if (!rows) {
    $("opening-list").replaceChildren();
    return;
  }
  $("opening-count").textContent = rows.length === 3 ? "三选一" : rows.length === 2 ? "二选一" : "";
  $("opening-hint").textContent = rows.length ?
    tierNames[state.tier] + " · 请在客户端选择" : "正在读取个人英雄卡，请留意客户端倒计时";
  const tied = rows.filter(r=>r.best).length > 1;
  $("opening-list").innerHTML = rows.map((row,i) =>
    '<div role="listitem" class="opening-card' + (row.best ? " best" : "") + '">' +
      '<div class="opening-order"><span>第 ' + (i+1) + ' 张</span>' +
      (row.best ? '<b>' + (tied ? "并列推荐" : "优先推荐") + '</b>' : '') + '</div>' +
      '<div class="opening-main">' + art("champions", row) +
        '<div><b>' + escapeHTML(row.name) + '</b><small>' + escapeHTML(row.title) + '</small></div>' +
        '<div class="opening-rate"><strong>' + pct(row.win_rate) + '</strong><small>' +
        (row.games ? samples(row.games) + (row.low_sample ? " · 小样本" : "") : "暂无样本") + '</small></div></div>' +
      (row.augments?.length ? '<p>强化参考 · ' + row.augments.map(escapeHTML).join("、") + '</p>' : '') +
    '</div>').join("");
}
function paintDraft() {
  const draft = state.draft;
  paintOpening(draft.opening);
  const swap = !!(state.client_options?.quick_swap && draft.ticket && !draft.opening);
  $("bench-hint").classList.toggle("enabled",swap);
  $("bench-hint").textContent = swap ? "点击即换人 · 当前英雄会被放回" :
    draft.swap_hint || "点击预览符文和胜率差";
  if (swap) benchPreview = null;
  if (benchPreview && (benchPreview.tier !== state.tier ||
      benchPreview.other?.id !== (draft.champion_id || undefined) ||
      !draft.bench.some(row=>row.id===benchPreview.best.id))) benchPreview = null;
  for (const key of ["team","bench"]) {
    const bench = key === "bench";
    $(key+"-list").innerHTML = draft[key].map((row, index)=>{
      const tag = bench ? "button" : "div";
      const watching = benchPreview?.best.id === row.id;
      const behavior = swap ? `data-swap="${escapeHTML(draft.ticket)}"` : `aria-pressed="${watching}"`;
      const attrs = bench ? `type="button" data-bench="${row.id}" ${behavior} ${swappingID?"disabled":""}
        aria-label="${swap?"换用":"预览"}${escapeHTML(row.name)}，胜率${pct(row.win_rate)}"` : "";
      const label = swappingID===row.id ? "换人中" : swap ? "换用" : watching ? "已预览" : "预览";
      return `<${tag} ${attrs} class="draft-row flex items-center gap-3 ${row.me ? "mine" : ""}">
        <span class="rank">${index+1}</span>${art("champions",row)}
        <span class="min-w-0 flex-1"><b>${escapeHTML(row.name)}</b> ${row.me ? "<em>自己</em>" : ""}
        <small>${escapeHTML(row.title)}</small></span><span class="text-right"><strong>${pct(row.win_rate)}</strong>
        <small>${samples(row.games)}${row.low_sample ? " · 小样本" : ""}</small></span>
        ${bench ? `<span class="bench-label">${label}</span>` : ""}</${tag}>`;
    }).join("") || '<p class="caption py-8 text-center">暂无英雄</p>';
  }
  const comparison = currentComparison();
  $("bench-compare").hidden = !comparison;
  if (!comparison) return;
  const {best, other, difference, cards} = comparison;
  const relative = other ? (other.me ? "当前" : "备选") + escapeHTML(other.name) : "";
  const text = !other || difference == null ? (benchPreview ? "暂无可对比的样本" : "备选中胜率最高") :
    difference < 0.001 ? `与${relative}胜率接近` :
    `比${relative}${comparison.lower ? "低" : "高"} ${(difference * 100).toFixed(1)} 个百分点`;
  $("bench-compare").innerHTML = `<div class="compare-caption">
    <h2>${icon("pulse")}${benchPreview ? "备选预览" : "换人参考"}</h2>
    ${benchPreview ? '<button type="button" data-reset-bench>返回推荐</button>' :
    `<span class="caption">${tierNames[state.tier]} · 高胜率强化</span>`}</div>
    <div class="comparison">${art("champions", best)}<strong>${escapeHTML(best.name)}</strong>
      <b>${pct(best.win_rate)}</b><span class="caption">${text}</span></div>
    <div class="scout-list">${cards.map(card=>`<div class="scout-card ${card.rarity}" data-scout="${card.id}" tabindex="0">
      ${art("augments",card)}<div><b>${escapeHTML(card.name)}</b>
        <small>${pct(card.win_rate)}${card.low_sample?" · 小样本":""}</small></div></div>`).join("")}</div>`;
}
function paintThreats() {
  const t = state.build.threat;
  const ad = Math.round(t.ratio_ad * 100);
  const labels = {crit:"暴击", heal:"回复", shield:"护盾", tank:"坦度"};
  $("threat-data").innerHTML = `
    <div class="split flex items-center justify-between"><span>物理伤害 <b>${ad}%</b></span>
      <span><b>${100-ad}%</b> 魔法伤害</span></div>
    <div class="meter" role="img" aria-label="物理占比 ${ad}%，魔法占比 ${100-ad}%">
      <i style="width:${ad}%"></i><i style="width:${100-ad}%"></i></div>
    <div class="grid grid-cols-4 gap-2 signals">${Object.entries(labels).map(([k,n])=>
      `<div class="signal ${t.scores[k]>=state.thresholds[k]?"high":""}" title="${n}威胁，满分 100">
        ${icon(k,16)}<span>${n}</span><b>${t.scores[k]}</b></div>`).join("")}</div>
    ${t.fed_alerts.length ? `<div class="alerts flex items-center flex-wrap gap-2">${icon("alert",16)}<strong>发育领先</strong>
      ${t.fed_alerts.map(e=>`<span title="发育系数 ${e.fed_weight}">${escapeHTML(e.name)} <b>${e.kda.join(" / ")}</b></span>`).join("")}</div>`
      : '<p class="quiet">暂无敌方英雄明显领先</p>'}`;
}
function paintBuild() {
  const b = state.build;
  $("synergy").textContent = b.synergies.length ? b.synergies.slice(0,3).join(" · ") :
    b.style?.id && b.style.id !== "auto" ? b.style.name : b.role_name + "路线";
  $("synergy").title = b.synergies.join(" · ");
  $("build").innerHTML = b.slots.map(r=>{
    const next = r.id === b.next_item?.id;
    const label = r.owned ? "已持有" : next ? "下一件" : r.locked ? "核心" :
      ({counter:"针对", synergy:"联动", boots:"移速", baseline:"常规", flex:"补位"})[r.kind];
    return `<li class="build-row flex items-center ${next?"next":""}">
      <span class="position">${r.owned ? icon("check",16) : r.slot}</span>
      <div class="item-art">${art("items",r)}${r.locked?icon("lock",14):""}</div>
      <div class="item-info min-w-0 flex-1"><h3>${escapeHTML(r.name)}<span class="price">${r.price.toLocaleString("zh-CN")} 金</span></h3>
      <p>${escapeHTML(r.reason)}</p></div>
      <span class="status ${r.owned?"owned":r.kind}">${label}</span></li>`;
  }).join("");
}
let previewRequest = 0;
function scoreDetail(id) {
  return state.offers?.flat().find(row=>row.id===id) ||
    state.recommendations?.find(row=>row.id===id);
}
function factors(row) {
  if (!row?.factors?.length) return "";
  return '<div class="score-factors"><b>推荐值 '+row.value+' 分</b>' +
    row.factors.map(f=>'<span>'+escapeHTML(f)+'</span>').join("")+'</div>';
}
async function previewCard(card, token) {
  try {
    const info = await jsonAPI("/api/preview/" + card.id);
    if (previewRequest !== token || info.id !== card.id || state.phase !== "IN_GAME" ||
        state.champion?.id !== info.champion || info.tier !== state.tier) return;
    const next = info.next_item;
    const stat = info.recommendation || card;
    const stats = info.hero_rate != null && stat.win_rate != null ?
      `<div class="caption">该英雄本分段胜率 ${pct(info.hero_rate)} · ${stat.tier && stat.tier!==state.tier?"全体":""}符文持有胜率 ${pct(stat.win_rate)}${stat.low_sample?"（小样本）":""}</div>` : "";
    $("preview").innerHTML = `<div class="flex flex-wrap items-center justify-between gap-2">
        <h3>锁定后出装预览</h3><span class="caption">${escapeHTML([info.style?.name,...info.synergies.slice(0,3)].filter(Boolean).join(" · "))}</span></div>
      <div class="preview-items grid grid-cols-6 gap-2">${info.slots.map(r=>
        `<div class="${r.owned?"already":r.id===next?.id?"proposed":""}" title="${escapeHTML(r.name)}">
          ${art("items",r)}<span>${escapeHTML(r.name)}</span></div>`).join("")}</div>
      <div class="preview-next">${next ? `<b>下一件 · ${escapeHTML(next.name)}</b>${escapeHTML(info.changed?next.reason:"当前出装顺序不变")}` : "六个装备栏已满"}</div>
      ${stats}${factors(info.recommendation)}`;
    $("preview").hidden = false;
  } catch { /* Preview is optional. Local search stays usable. */ }
}
function renderResults(keepScroll = false) {
  const token = ++previewRequest;
  $("preview").hidden = true;
  if (!state?.champion) return;
  hideTip();
  const q = $("search").value.trim().toLowerCase().replace(/[\s·_\-！!]/gu,"");
  const filtered = catalog.filter(c=>!state.selected.includes(c.id) && (!rarity || c.rarity === rarity));
  function score(c) {
    const keys = [c.name.toLowerCase().replace(/[\s·_\-！!]/gu,""), c.initials, c.pinyin, c.id];
    return keys.includes(q) ? 3 : keys.some(v=>v.startsWith(q)) ? 2 : keys.some(v=>v.includes(q)) ? 1 : 0;
  }
  const matches = q ? filtered.filter(c=>score(c)).sort((a,b)=>score(b)-score(a) ||
      (state.values?.[b.id]||0) - (state.values?.[a.id]||0)) :
    (state.recommendations || []).map(row => byID[row.id] && {...byID[row.id], ...row})
      .filter(c => c && !state.selected.includes(c.id) && (!rarity || c.rarity===rarity)).slice(0,12);
  $("rarities").querySelectorAll("button").forEach(b=>b.setAttribute("aria-pressed", b.dataset.rarity===rarity));
  $("list-title").textContent = q ? "搜索结果 · "+matches.length : "本局推荐";
  $("list-caption").textContent = tierNames[state.tier]+(q ? " · 点击锁定符文" : " · 推荐分与持有胜率 · 悬停看依据");
  $("no-results").hidden = matches.length !== 0;
  $("results").classList.toggle("searching", Boolean(q));
  $("results").hidden = matches.length === 0;
  const scroll = keepScroll===true ? $("results").scrollTop : 0;
  $("results").innerHTML = matches.map(c=>{
    const grade = c.value ?? state.values?.[c.id];
    const stat = q ? (scoreDetail(c.id) || c) : c;
    const rate = (stat.tier && stat.tier !== state.tier ? "全体 " : "") + pct(stat.win_rate);
    return `<button class="card ${c.rarity}" data-lock="${c.id}"
      aria-label="锁定${escapeHTML(c.name)}，${rarityNames[c.rarity]}，推荐值 ${grade??"—"} 分，持有胜率${rate}">
      <span class="card-art">${art("augments",c)}</span>
      <span class="card-meta"><b>${escapeHTML(c.name)}</b>
      <span class="rate"><strong>${grade??"—"}<small> 分</small></strong><span>${rate}</span>
        ${stat.low_sample && stat.games ? '<small>小样本</small>' : ""}</span></span>
      ${q ? `<span class="search-copy"><span>${rarityNames[c.rarity]} · ${stat.games ? samples(stat.games) : "暂无统计"}</span>
        ${escapeHTML(c.description)}</span><span class="lock-label">锁定</span>` :
        ""}</button>`;
  }).join("");
  $("results").scrollTop = scroll;
  if (q && matches.length === 1 && state.selected.filter(Boolean).length < (state.pick_limit || 6))
    previewCard(matches[0], token);
}
function paintAugments() {
  const route = state.build.slots.map(r=>r.id+Number(r.owned)).join("-");
  const key = [catalogKey,...state.selected,...(state.auto_ids||[]),state.reviewing,
    state.tier,state.style?.id,state.style?.locked,JSON.stringify(state.recommendations),
    JSON.stringify(state.values),JSON.stringify(state.offers),route].join("/");
  if (renderedKey === key) return;
  renderedKey = key;
  const count = state.selected.filter(Boolean).length;
  $("picked").textContent = count + " / " + state.selected.length;
  $("selection-hint").textContent = count === 4 && state.selected.length === 4 ?
    "可继续添加至 6 个" : count ? "点击已选符文移除" : "点击符文锁定";
  $("slots").classList.toggle("extended",state.selected.length > 4);
  $("slots").innerHTML = state.selected.map((id,index)=>{
    const c = byID[id];
    return c ? `<button class="slot active ${c.rarity}" data-remove="${c.id}" aria-label="移除${escapeHTML(c.name)}">
      ${art("augments",c)}<span>${escapeHTML(c.name)}</span>${icon("cross",13)}
      ${state.auto_ids?.includes(id)?'<small class="auto-tag">自动</small>':""}</button>` :
      `<div class="slot blank" aria-label="空槽位 ${index+1}">${icon("add",22)}</div>`;
  }).join("");
  paintOffers(state.offers || [], state.reviewing);
  renderResults(true);
}
function paintOffers(offers, reviewing) {
  const recognized = offers.some(group=>group.length);
  if (!recognized) { $("quick-mount").replaceChildren(); return; }
  const active = offers.filter(group=>group.length===1 && group[0].best).length;
  const partial = offers.some(group=>!group.length);
  const title = reviewing ? "等待确认已选项" : partial ? "已识别的海克斯" : "当前海克斯";
  const hint = reviewing ? "未识别到已选图标时，可点击补记" :
    state.vision?.auto_record ? "请在游戏内选择，确认图标后自动记录" : "在游戏内选好后，点击这里记录";
  $("quick-mount").innerHTML = `<section class="quick">
    <div class="quick-heading"><h3>${title}</h3><small>${hint}</small></div>
    <div class="grid grid-cols-3 gap-2 offer-grid${offers.length===4?" four-offers":""}">${offers.map((group,i)=>{
      const ambiguous = group.length>1;
      const best = !ambiguous && group[0]?.best;
      const label = ambiguous ? group.length+" 个相似候选" : best ? (active>1?"并列推荐":"优先推荐") : "";
      const rows = group.map(row=>{
        const c = byID[row.id];
        if (!c) return "";
        const tier = row.tier===state.tier ? "" : tierNames[row.tier]+" · ";
        const stats = row.games ? tier+"胜率 "+pct(row.win_rate)+" · "+samples(row.games) : "暂无该英雄样本";
        return `<button type="button" class="${c.rarity}" data-lock="${c.id}" ${row.selected?"disabled":""}
          aria-label="记录${escapeHTML(c.name)}，推荐值 ${row.value} 分">
          <span class="offer-hero">${art("augments",c)}<b>${escapeHTML(c.name)}</b></span>
          <span class="offer-value"><strong>${row.value}</strong> 分${row.selected?" · 已选":""}</span>
          <span class="score-line"><i style="width:${row.value}%"></i></span>
          <span class="offer-rate">${stats}${row.low_sample&&row.games?" · 小样本":""}</span>
          <span class="offer-why">${escapeHTML(row.reason)}</span></button>`;
      }).join("");
      return `<div class="quick-list ${best?"best":""} ${ambiguous?"collided":""}">
        <div class="quick-order"><small>第 ${i+1} 张</small><b>${label}</b></div>
        <div class="offer-rows">${rows||'<span class="waiting">等待识别，请露出图标和卡名</span>'}</div></div>`;
    }).join("")}</div>
    <p class="score-note">推荐值满分 100，综合英雄样本、流派、已购装备、已选强化和敌方威胁。相似图标需手动确认。</p>
  </section>`;
}
function showTip(button) {
  if (button.closest(".searching")) return;
  const card = button.dataset.scout ? currentComparison()?.cards.find(c=>c.id===button.dataset.scout) :
    byID[button.dataset.lock || button.dataset.remove];
  if (!card) return;
  const tip = $("card-info");
  const row = button.dataset.lock ? scoreDetail(card.id) : null;
  const stat = row || card;
  tip.innerHTML = `<b class="${card.rarity}">${rarityNames[card.rarity]} · ${escapeHTML(card.name)}</b>
    <p>${escapeHTML(card.description)}</p><small>${stat.games ? (stat.tier && stat.tier!==state.tier?"全体 · ":"")+samples(stat.games) +
    " · 持有胜率 " + pct(stat.win_rate) + (stat.low_sample ? " · 样本较少" : "") : "暂无统计"}</small>${factors(row)}`;
  tip.hidden = false;
  const rect = button.getBoundingClientRect();
  tip.style.left = Math.max(8,Math.min(rect.left,innerWidth-tip.offsetWidth-8))+"px";
  tip.style.top = Math.max(8,Math.min(innerHeight-tip.offsetHeight-8,
    rect.top > tip.offsetHeight + 15 ? rect.top - tip.offsetHeight - 8 : rect.bottom + 8)) + "px";
}
function hideTip(){ $("card-info").hidden = true; }
function paint() {
  paintContext();
  const draft = state.phase === "CHAMP_SELECT", game = state.phase === "IN_GAME" && state.build?.champion;
  $("ingame").hidden = !game;
  $("draft").hidden = !draft;
  $("idle").hidden = Boolean(game || draft);
  if (draft) paintDraft();
  else if (game) {
    paintThreats();
    paintBuild();
    paintAugments();
  } else {
    const [title, detail] = ({
      pending:["对局已找到", "请在游戏客户端确认接受对局。"],
      accepted:["已接受对局", "正在等待其他玩家确认。"],
      declined:["已拒绝对局", "请在客户端查看匹配状态。"],
      unknown:["正在确认对局", "请在游戏客户端查看就绪状态。"],
      manual:["请手动接受对局", "无法确认是海克斯大乱斗，未自动接受。"],
      submitted:["已发送接受请求", "等待客户端确认，本轮不会重复提交。"],
      failed:["自动接受未确认", "请立即查看客户端并手动确认。"],
      IDLE:["等待英雄选择", "进入选人阶段后，自动显示我方与备选英雄的胜率。"],
      IN_GAME:["等待对局数据", "正在读取本地对局信息，连接后将自动显示推荐。"],
      POST_GAME:["本局已结束", "下一局开始时，强化符文和装备建议会自动重置。"]
    })[state.ready || state.phase];
    $("idle").innerHTML = `<div class="idle-icon">${icon("radio",38)}</div><h2>${title}</h2><p>${detail}</p>`;
  }
  document.dispatchEvent(new CustomEvent("pilot-state",{detail:state}));
}
$("phase").addEventListener("change", e=>action("mock/phase",e.target.value === "OPENING" ?
  {phase:"CHAMP_SELECT", opening:true} : {phase:e.target.value}));
$("sync").addEventListener("click", ()=>action("sync"));
$("search").addEventListener("input", renderResults);
function chooseAction(b) {
  if (!b) return;
  const d = b.dataset;
  if (d.swap) return swapHero(b);
  if (d.bench) return previewHero(d.bench);
  if ("resetBench" in d) { ++benchRequest; benchPreview = null; paintDraft(); return; }
  if (d.tier) return action("tier",{tier:d.tier});
  if ("rarity" in d) { rarity = d.rarity; renderResults(); }
  if (d.lock) {
    if (state.selected.filter(Boolean).length >= (state.pick_limit || 6)) {
      toast("已选满六个，请先移除一个符文"); return;
    }
    $("search").value = "";
    return action("augments",{id:Number(d.lock)});
  }
  if (d.remove) return action("augments/"+d.remove, null, "DELETE");
}
document.addEventListener("click", e=>chooseAction(e.target.closest("button")));
for (const type of ["mouseover","focusin"]) document.addEventListener(type, e=>{
  const b = e.target.closest?.("button[data-lock],button[data-remove],[data-scout]");
  if (b) showTip(b);
});
for (const type of ["mouseout","focusout","scroll"]) document.addEventListener(type,hideTip,true);
window.addEventListener("resize",hideTip);
document.addEventListener("keydown",e=>{ if (e.key==="Escape") hideTip(); });
window.addEventListener("pagehide", disconnect);
window.addEventListener("pageshow", event => { if (event.persisted) connect(); });
if (window.chrome?.webview?.postMessage) {
  const bridge = window.chrome.webview;
  const mini = $("mini");
  const autoMini = $("auto-mini");
  const passMouse = $("mini-pass");
  const adjust = $("adjust-mini"), layoutEdit = $("mini-layout-edit");
  let editing = false, layoutSupported = false;
  adjust.onclick = layoutEdit.onclick = () => {
    if (layoutSupported && !compact)
      bridge.postMessage(editing ? "mini-layout-done" : "mini-layout-edit");
  };
  $("mini-layout-reset").onclick = () => {
    if (layoutSupported && !compact) bridge.postMessage("mini-layout-reset");
  };
  let passing = false;
  let anchorFrame = 0;
  function placeExpand() {
    if (!passing || !compact || anchorFrame) return;
    anchorFrame = requestAnimationFrame(() => {
      anchorFrame = 0;
      if (!passing || !compact || document.hidden || mini.hidden) return;
      const box = mini.getBoundingClientRect();
      if (box.width && box.height) {
        // Only report the visible button. The native host verifies and scales
        // these edges against its own client area, including on HiDPI displays.
        const edges = [innerWidth, innerHeight, box.left, box.top, box.right, box.bottom];
        bridge.postMessage("mini-expand:" + edges.map(Math.round).join(","));
      }
    });
  }
  function syncPass() {
    const active = compact && passing;
    document.body.classList.toggle("mouse-pass",active);
    $("mini-strip").inert = active;
    if (active) {
      toggleShade(false);
      placeExpand();
    } else {
      document.body.classList.remove("expand-mounted","expand-fallback");
      $("mini-pass-note").textContent = "鼠标穿透";
    }
    lastMini = "";
  }
  window.addEventListener("resize",placeExpand);
  document.addEventListener("visibilitychange",placeExpand);
  new ResizeObserver(placeExpand).observe(mini);
  passMouse.onchange = () => bridge.postMessage(passMouse.checked ? "mini-pass-on" : "mini-pass-off");
  let supported = false, compact = false, lastMini = "", lastRoute = "";
  let autoMiniSupported = false, matchNumber;
  const avoidFour = $("avoid-four");
  let avoiding = false, lastRow = "", mainScroll = 0;
  function syncGameWindow() {
    $("auto-mini-setting").hidden = !autoMiniSupported || !!state?.mock;
    if (!supported || !state || state.mock || !autoMiniSupported) return;
    const next = state.phase === "IN_GAME" ? state.match_number : 0;
    if (!Number.isInteger(next) || next === matchNumber) return;
    // Do not interrupt configuration or calibration. A game can end while
    // the dialog remains open, in which case the pending start is discarded.
    if (next && (editing || document.querySelector("dialog[open]"))) return;
    const previous = matchNumber;
    matchNumber = next;
    lastRow = "";
    if (previous > 0 || !next) bridge.postMessage("game-end");
    if (next) bridge.postMessage("game-start");
  }
  autoMini.onchange = () => bridge.postMessage(autoMini.checked ? "auto-mini-on" : "auto-mini-off");
  document.addEventListener("pilot-state",syncGameWindow);
  document.addEventListener("close",syncGameWindow,true);
  function syncFourCards() {
    if (!supported || $("avoid-four-setting").hidden || !state) return;
    const v = state.vision || {};
    const enabled = avoidFour.checked && !state.mock && state.phase === "IN_GAME" &&
      state.build?.champion && v.enabled;
    let command = "four-end";
    if (enabled && (v.four_cards === "blocked" || v.four_cards === "visible")) {
      const canMove = (v.status === "active" || v.status === "panel") &&
        !editing && !document.hidden && !document.querySelector("dialog[open]");
      command = canMove && v.four_cards === "blocked" ? "four-blocked" : "four-visible";
    }
    if (command === lastRow) return;
    lastRow = command;
    if (command === "four-blocked" && !compact) mainScroll = window.scrollY;
    bridge.postMessage(command);
  }
  avoidFour.onchange = () => bridge.postMessage(avoidFour.checked ? "avoid-four-on" : "avoid-four-off");
  document.addEventListener("pilot-state",syncFourCards);
  document.addEventListener("close",syncFourCards,true);
  document.addEventListener("visibilitychange",syncFourCards);
  const shade = $("mini-opacity"), quickShade = $("quick-opacity");
  let opacitySupported = false, sizeSupported = false;
  function showWindowControls() {
    adjust.hidden = compact || !layoutSupported;
    $("mini-layout-controls").hidden = !layoutSupported;
    shade.hidden = !compact || !(opacitySupported || sizeSupported);
    $("window-mini-size").hidden = $("quick-mini-size").hidden = !sizeSupported;
    $("window-opacity").hidden = $("quick-shade").hidden = !opacitySupported;
  }
  function toggleShade(open) {
    quickShade.hidden = !open;
    shade.setAttribute("aria-expanded",String(open));
    if (open) $(sizeSupported ? "quick-mini-size-range" : "quick-opacity-range").focus();
  }
  function reflectSlider(key,value) {
    for (const prefix of ["", "quick-"]) {
      const input = $(prefix + key + "-range");
      input.value = String(value);
      input.setAttribute("aria-valuetext",value + (key==="opacity" ? "% 不透明" : "%"));
      $(prefix + key + "-value").value = value + "%";
    }
  }
  for (const key of ["opacity","mini-size"]) {
    const resize = key === "mini-size";
    const apply = (value,save) => {
      if (!Number.isInteger(value)) return;
      if (resize ? !sizeSupported || value < 80 || value > 150 || value % 5 :
          !opacitySupported || value < 30 || value > 100) return;
      reflectSlider(key,value);
      // Do not move the slider underneath the pointer during a resize drag.
      if (save || !resize) bridge.postMessage(key + (save ? "-save-" : "-preview-") + value);
    };
    for (const prefix of ["", "quick-"]) {
      const slider = $(prefix + key + "-range");
      slider.oninput = () => apply(slider.valueAsNumber, false);
      slider.onchange = () => apply(slider.valueAsNumber, true);
      $(prefix + key + "-reset").onclick = () => apply(100, true);
    }
  }
  shade.onclick = () => toggleShade(quickShade.hidden);
  document.addEventListener("pointerdown", e => {
    if (!quickShade.hidden && !quickShade.contains(e.target) && !shade.contains(e.target))
      toggleShade(false);
  });
  document.addEventListener("keydown", e => {
    if (!quickShade.hidden && e.key === "Escape") { toggleShade(false); shade.focus(); }
  });
  const toggleMini = () => bridge.postMessage(compact ? "mini-off" : "mini-on");
  mini.onclick = toggleMini;
  $("mini-offers").onclick = e => {
    if (e.target.closest("[data-check-vision]")) {
      bridge.postMessage("mini-off");
      document.dispatchEvent(new Event("open-vision-settings"));
      return;
    }
    if (e.target.closest("[data-expand]")) bridge.postMessage("mini-off");
  };
  const route = $("mini-route");
  route.addEventListener("error", event => {
    const img = event.target;
    if (img.tagName === "IMG") img.remove();
  },true);
  function paintMiniRoute(build) {
    const rows = build.slots || [], next = build.next_item;
    const ad = Math.round(100*build.threat.ratio_ad);
    // The counter-build can change at the far end while the next item stays put.
    const key = JSON.stringify([assetsKey,rows,next?.id]);
    const summary = $("mini-summary");
    if (key !== lastRoute) {
      lastRoute = key;
      updateRouteIcons(rows,next);
      const label = next ? `<span>下一件</span><strong>${escapeHTML(next.name)}</strong>` :
        rows.length===6 && rows.every(r=>r.owned) ? "六件已购齐" : "等待出装数据";
      summary.innerHTML = `<b>${label}</b><small></small>`;
    }
    const share = `物 ${ad}% · 魔 ${100-ad}%`;
    if (summary.lastElementChild.textContent !== share) {
      summary.lastElementChild.textContent = share;
      summary.title = (next ? "下一件 · "+next.name+"\n" : "") + `物理 ${ad}% · 魔法 ${100-ad}%`;
    }
  }
  function updateRouteIcons(rows,next) {
    route.innerHTML = rows.map((r,i) => {
      const current = !r.owned && r.id === next?.id;
      const status = r.owned ? "已购" : current ? "下一件" : "待购";
      const text = [`第 ${i+1} 件`,r.name,status, r.price ? r.price.toLocaleString("zh-CN")+" 金" : ""]
        .filter(Boolean).join(" · ") + (r.reason ? "\n"+r.reason : "");
      const image = assets.items?.[r.id] ? art("items",r) : "";
      return `<li class="${r.owned?"owned":current?"next":""}" data-item="${escapeHTML(r.id)}"
          title="${escapeHTML(text)}" aria-label="${escapeHTML(text)}" ${current?'aria-current="step"':""}>
        <span class="mini-gear">${image}<span class="gear-fallback" aria-hidden="true">${escapeHTML(r.name.slice(0,2))}</span>
          ${r.owned?'<i>'+icon("check",11)+'</i>':""}</span>
        <span class="gear-label">${escapeHTML(r.name)}</span></li>`;
    }).join("");
  }
  function paintMiniDamage(d, offers) {
    const row = $("mini-damage"), title = $("mini-title");
    row.hidden = !d || offers;
    $("mini-strip").classList.toggle("with-recap",!!d);
    title.classList.toggle("recap-title",!!d && offers);
    if (!d) {
      for (const id of ["mini-current","mini-total","mini-count"]) $(id).replaceChildren();
      return;
    }
    const hint = {
      paused:"已暂停", covered:"有遮挡", reading:"识别中", hidden:"待识别", missed:"未读到",
      missing:"缺语言包", unavailable:"不可用", display:"检查屏幕", permission:"检查权限", mock:"演示"
    }[d.status];
    const current = d.current == null ? hint || "—" : d.current.toLocaleString("zh-CN");
    const total = d.records.length ? d.total.toLocaleString("zh-CN") : "—";
    const observed = "已记 " + d.records.length + "/" + d.deaths;
    row.title = "只合计已识别的阵亡回顾，存活脱战的输出可能漏记";
    $("mini-current").textContent = current;
    $("mini-total").textContent = total;
    $("mini-count").textContent = observed;
    // During card choices keep the full card grid, selected augments and build visible.
    if (offers) {
      title.title += " · " + observed + " · " + row.title;
      title.textContent = "本次 " + current + "　累计 " + total;
    }
  }
  function presentSmallWindow() {
    const game = state?.phase === "IN_GAME";
    mini.hidden = !supported || !(game || compact);
    if (!compact) return;
    if (!game) {
      // Real sessions already sent game-end. Older hosts and demos use manual mode.
      paintMiniDamage(null,false);
      if (state && (state.mock || !autoMiniSupported)) bridge.postMessage("mini-off");
      return;
    }
    const ready = !!state.build?.champion;
    $("mini-waiting").hidden = ready;
    $("mini-offers").hidden = $("mini-picks").hidden = $("mini-item").hidden = !ready;
    if (!ready) {
      paintMiniDamage(null,false);
      $("mini-title").textContent = $("mini-title").title = "对局中 · 等待数据";
      return;
    }
    const v = state.vision || {};
    const issue = visionIssues[v.status];
    const title = issue?.[0] || (avoiding ? "四选一 · 自动避让" :
      state.reviewing ? "核对已选" : v.status==="panel" ? "识别中" :
      v.auto_record ? "自动记录" : v.enabled ? "识别中" : "手动记录");
    $("mini-title").textContent = state.champion.name + " · " +
      (!avoiding && state.style?.locked ? state.style.name + " · " : "") + title;
    $("mini-title").title = $("mini-title").textContent;
    const shown = !!state.offers?.some(group => group.length);
    paintMiniDamage(state.damage,shown);
    paintMiniRoute(state.build);
    const cache = [catalogKey,assetsKey,v.enabled,v.status,v.auto_record,state.champion.id,...state.selected,
      ...(state.auto_ids||[]),JSON.stringify(state.offers)].join("/");
    if (cache === lastMini) return;
    lastMini = cache;
    const extended = state.selected.length > 4;
    const count = state.selected.filter(Boolean).length;
    $("mini-strip").classList.toggle("extra-picks",extended);
    $("mini-strip").classList.toggle("no-offers",!shown);
    $("mini-offers").classList.toggle("four-offers",!!shown && state.offers.length===4);
    $("mini-offers").innerHTML = shown ? state.offers.map((group,i) => {
      const row = group[0], card = byID[row?.id];
      if (group.length>1) {
        const options = group.map(c=>({
          name:byID[c.id]?.name || "载入中",
          score:c.games ? c.value : null
        }));
        const names = options.map(c=>c.name+" "+(c.score===null?"暂无样本":c.score+"分")).join("、");
        return `<button type="button" data-expand class="mini-review"
            title="${escapeHTML(names)}" aria-label="第 ${i+1} 张有相似图标，展开核对${escapeHTML(names)}">
          ${options.slice(0,2).map(c=>`<span><b>${escapeHTML(c.name)}</b><em>${c.score===null?"—":Number(c.score)+"<i>分</i>"}</em></span>`).join("")}
          <small>${group.length} 个候选 · 核对</small></button>`;
      }
      if (!card) {
        return `<button type="button" data-expand class="mini-review">
          <span>第 ${i+1} 张</span><b>待识别</b><small>展开查看</small></button>`;
      }
      return `<button type="button" class="mini-card ${row.best?"best":""}" data-lock="${card.id}"
        title="${escapeHTML(card.name+" · "+row.reason)}"
        aria-label="记录${escapeHTML(card.name)}，推荐值 ${row.value} 分" ${row.selected ? "disabled":""}>
        <span>${art("augments",card)}<b>${escapeHTML(card.name)}</b></span>
        <strong>${row.value}<small> 分</small></strong>
        <small>${row.selected?"已选":row.best?"优先推荐":row.low_sample?"小样本":"胜率 "+pct(row.win_rate)}</small>
      </button>`;
    }).join("") :
      `<button type="button" data-check-vision>
        <b>${issue?.[0] || (extended?"已记录 "+count+" 个海克斯":!v.enabled?"开启海克斯识别":
            v.status==="loading"?"正在载入图标":"等待海克斯选项")}</b>
        <small>${issue?.[1] || (v.status==="panel" && v.auto_record ? "切回游戏后自动核对已选图标" :
          v.enabled && v.auto_record ? "悬停游戏底部海克斯图标可复核" :
          v.enabled?"检查显示器与图标位置":passing?"展开主窗口后设置":"点击设置")}</small></button>`;
    $("mini-picks").classList.toggle("extended",extended);
    $("mini-picks").innerHTML = state.selected.map((id,i) => {
      const card = byID[id];
      return card ? `<span title="${escapeHTML(card.name)}">${art("augments",card)}
        <b>${escapeHTML(card.name)}</b></span>` : `<span class="free">空位 ${i+1}</span>`;
    }).join("");
  }
  document.addEventListener("pilot-state",presentSmallWindow);
  $("profile-folder").hidden = false;
  $("profile-folder").onclick = () => bridge.postMessage("open-profile");
  bridge.addEventListener("message", ({data}) => {
    if (typeof data !== "string") return;
    if (data.startsWith("upgrade:")) {
      document.dispatchEvent(new CustomEvent("pilot-upgrade",{detail:data.slice(8)}));
      return;
    }
    if (data === "expand-mounted" || data === "expand-fallback") {
      if (!compact || !passing) return;
      const mounted = data === "expand-mounted";
      document.body.classList.toggle("expand-mounted",mounted);
      document.body.classList.toggle("expand-fallback",!mounted);
      $("mini-pass-note").textContent = mounted ? "鼠标穿透" : "点托盘展开";
      return;
    }
    const passPref = /^mini-pass-(on|off)(-temporary)?$/.exec(data);
    if (passPref) {
      $("mini-pass-setting").hidden = false;
      passMouse.checked = passPref[1] === "on";
      if (passPref[2]) toast("鼠标穿透已调整，配置目录不可写，仅本次生效");
      return;
    }
    if (["mouse-pass-active","mouse-pass-idle","mouse-pass-unavailable"].includes(data)) {
      passing = data === "mouse-pass-active";
      syncPass();
      if (data === "mouse-pass-unavailable") toast("系统未能切换鼠标穿透，请展开主窗口重试");
      if (compact) presentSmallWindow();
      return;
    }
    const gamePref = /^auto-mini-(on|off)(-temporary)?$/.exec(data);
    if (gamePref) {
      autoMiniSupported = true;
      autoMini.checked = gamePref[1] === "on";
      if (gamePref[2]) toast("自动小窗设置已调整，配置目录不可写，仅本次生效");
      syncGameWindow();
      return;
    }
    const avoidance = /^avoid-four-(on|off)(-temporary)?$/.exec(data);
    if (avoidance) {
      $("avoid-four-setting").hidden = false;
      avoidFour.checked = avoidance[1] === "on";
      if (avoidance[2]) toast("避让设置已调整，配置目录不可写，仅本次生效");
      syncFourCards();
      return;
    }
    if (data === "mini-layout-unavailable") {
      toast("暂时无法打开小窗预览，请重新尝试");
      return;
    }
    const layout = /^mini-layout-(open|closed)-(custom|default)(-temporary)?$/.exec(data);
    if (layout) {
      const wasEditing = editing;
      layoutSupported = true;
      editing = layout[1] === "open";
      const custom = layout[2] === "custom";
      adjust.setAttribute("aria-pressed",String(editing));
      layoutEdit.setAttribute("aria-pressed",String(editing));
      adjust.title = editing ? "关闭小窗预览，保留调整" : "在桌面调整小窗位置和大小";
      $("adjust-mini-text").textContent = editing ? "完成调整" : "调整小窗";
      layoutEdit.textContent = editing ? "完成调整" : "调整位置和大小";
      $("mini-size-reset").textContent = custom ? "恢复手调大小" : "恢复默认大小";
      $("mini-size-hint").textContent = custom ?
        "100% 为上次手动调整的尺寸。滑块按比例缩放，保持小窗右上角位置。" :
        "100% 随屏幕高度自动适配。松手即保存，小窗和主窗口分别记忆。";
      const error = "配置目录不可写，小窗布局仅本次生效";
      $("mini-layout-note").classList.toggle("error",!!layout[3]);
      setNotice("mini-layout-note",layout[3] ? error : editing ?
        "拖动预览窗标题栏移动，拖边框或四角缩放。松手自动保存。" : "");
      if (layout[3] && !editing) toast(error);
      showWindowControls();
      if (wasEditing && !editing) { syncGameWindow(); syncFourCards(); }
      return;
    }
    const size = /^mini-size-([89][05]|1[0-4][05]|150)(-temporary)?$/.exec(data);
    if (size) {
      sizeSupported = true;
      showWindowControls();
      reflectSlider("mini-size", Number(size[1]));
      if (size[2]) toast("小窗大小已调整，配置目录不可写，仅本次生效");
      return;
    }
    const opacity = /^opacity-(100|[3-9]\d)(-temporary)?$/.exec(data);
    if (opacity) {
      opacitySupported = true;
      showWindowControls();
      reflectSlider("opacity", Number(opacity[1]));
      if (opacity[2]) toast("不透明度已调整，配置目录不可写，仅本次生效");
      return;
    }
    if (data === "opacity-unavailable") {
      opacitySupported = false;
      toggleShade(false);
      showWindowControls();
      toast("系统暂不支持调整窗口不透明度");
      return;
    }
    if (data === "mini-on" || data === "mini-off" || data === "mini-auto") {
      const restoreScroll = avoiding && data === "mini-off";
      supported = true;
      avoiding = data === "mini-auto";
      compact = data !== "mini-off";
      syncPass();
      showWindowControls();
      toggleShade(false);
      document.body.classList.toggle("compact",compact);
      mini.setAttribute("aria-pressed",String(compact));
      mini.title = avoiding ? "恢复主窗口，本轮不再自动收起" :
        compact ? "恢复完整面板" : "切换到小窗";
      $("mini-label").textContent = compact ? "展开" : "小窗";
      lastMini = "";
      presentSmallWindow();
      window.scrollTo(0,restoreScroll ? mainScroll : 0);
      syncGameWindow();
      syncFourCards();
      return;
    }
    if (typeof data !== "string" || !/^pin-(on|off)(-temporary)?$/.test(data)) return;
    const pinned = data.startsWith("pin-on");
    $("pin").hidden = false;
    $("pin").setAttribute("aria-pressed", String(pinned));
    $("pin").title = pinned ? "取消窗口置顶" : "让助手显示在其他普通窗口上方";
    $("pin-label").textContent = pinned ? "已置顶" : "置顶";
    if (data.endsWith("-temporary")) toast("已切换置顶状态，配置目录不可写，仅本次生效");
  });
  $("pin").onclick = () => bridge.postMessage(
    $("pin").getAttribute("aria-pressed") === "true" ? "pin-off" : "pin-on"
  );
  bridge.postMessage("pin-status");
  bridge.postMessage("mini-status");
  bridge.postMessage("mini-size-status");
  bridge.postMessage("mini-layout-status");
  bridge.postMessage("auto-mini-status");
  bridge.postMessage("mini-pass-status");
  bridge.postMessage("avoid-four-status");
  bridge.postMessage("opacity-status");
}
connect();
