"use strict";

// A fresh loopback session invalidates old controls. Never replay a failed action.
let panelToken = "";
// Bound both response headers and the JSON body. A stalled WebView fetch may
// not promptly reject after abort(), so the deadline also settles the caller.
async function panelRequest(path, options = {}, ms = 3000, message = "读取本机设置超时。") {
  const parent = options.signal;
  const ctrl = new AbortController();
  const stopped = new DOMException("请求已取消", "AbortError");
  if (parent?.aborted) throw stopped;
  let timer, cancel;
  const deadline = new Promise((_,reject) => {
    cancel = () => reject(stopped);
    parent?.addEventListener("abort",cancel,{once:true});
    timer = setTimeout(() => reject(new Error(message)),ms);
  });
  try {
    const request = jsonAPI("/api/" + path, {...options,cache:"no-store",signal:ctrl.signal});
    return await Promise.race([request,deadline]);
  } finally {
    clearTimeout(timer);
    parent?.removeEventListener("abort",cancel);
    ctrl.abort();
  }
}
async function panelSession(signal) {
  const reply = await panelRequest("panel", {headers:{"X-Pilot-Panel":"1"},signal},3000,
    "连接本机面板超时，未提交更改。请重试。");
  if (typeof reply?.token !== "string" || !reply.token) throw Error("面板已失效，请重新打开助手。");
  return reply.token;
}
async function panelPost(path, body, signal) {
  const token = panelToken || await panelSession(signal);
  if (signal?.aborted) throw new DOMException("请求已取消","AbortError");
  panelToken = token;
  const testing = path === "coach/test";
  const timeout = testing ? "连接测试超时，仍可保存设置。" :
    path === "update/check" ? "检查请求未确认，请稍后重试。" :
    path === "bench/swap" ? "换人结果未确认，请查看游戏客户端。" :
    path === "vision/history/clear" ? "未能确认清空结果，请重新查看记录。" :
    "保存结果未确认，请重新读取设置后核对。";
  try {
    return await panelRequest(path, {
      method: "POST", signal,
      headers: {"Content-Type":"application/json", "X-Pilot-Token":token},
      body: JSON.stringify(body)
    }, testing ? 14500 : 6500, timeout);
  } catch (error) {
    if (token === panelToken && error.name !== "AbortError") panelToken = "";
    throw error;
  }
}

(() => {
  const dialog = $("coach-settings");
  const form = $("coach-config");
  const fields = $("api-fields");
  const key = $("api-key");
  const clear = $("clear-key");
  const enabled = $("ai-enabled");
  let epoch = 0;
  let saved = null;
  const address = $("api-url"), model = $("api-model"), retry = $("retry-coach");
  let saving = false, loading = null, testing = null, requested = false;
  const edited = new Set();
  function result(message, kind = "") {
    $("test-result").textContent = message;
    $("test-result").dataset.kind = kind;
    if (message && kind !== "pending" && dialog.open && !$("api-section").hidden)
      $("test-result").scrollIntoView({block:"nearest"});
  }
  function controls() {
    // Loading and testing are optional. Never gate editing or saving on either.
    fields.disabled = saving;
    $("test-coach").disabled = saving || clear.checked;
    $("test-coach").textContent = testing ? "取消测试" : "测试连接与延迟";
    $("save-coach").disabled = saving;
    $("save-coach").textContent = saving ? "正在保存…" : "保存并应用";
    retry.disabled = saving || !!loading;
    $("clear-key-label").hidden = !saved?.has_key;
    key.disabled = clear.checked;
    enabled.disabled = clear.checked;
    key.placeholder = clear.checked ? "保存后删除本机密钥" :
      saved?.has_key ? "已保存，留空沿用原密钥" : "填写密钥";
    $("api-key-note").textContent = clear.checked ? "保存后将同时关闭参谋并删除原密钥。" :
      saved?.has_key ? "密钥仅保存在本机。更换服务地址时，请重新输入密钥。" :
      "密钥明文保存到本机 .env 文件，请勿分享。";
  }
  function readForm() {
    return {
      enabled:enabled.checked,
      base_url:$("api-url").value.trim(),
      model:$("api-model").value.trim(),
      api_key:key.value.trim(),
      clear_key:clear.checked
    };
  }
  function failure(error) {
    result(error instanceof TypeError || error instanceof SyntaxError ?
      "本地服务暂不可用，请稍后重试。" : error.message, "error");
  }
  let savingClient = false;
  function reflectClient() {
    const active = state?.client_options;
    if (savingClient) return;
    $("auto-accept").disabled = $("quick-swap").disabled = !active;
    $("auto-accept").checked = !!active?.auto_accept;
    $("quick-swap").checked = !!active?.quick_swap;
    $("client-mode").textContent = state?.mock ? "模拟模式只在本次演示中生效，不接触游戏客户端。" :
      "以下两项客户端操作仅限海克斯大乱斗，默认关闭。";
    const badges = [];
    if (active?.auto_accept) badges.push("自动接受");
    if (active?.quick_swap) badges.push("快速换人");
    $("client-badge").hidden = !badges.length;
    $("client-badge").textContent = badges.join(" · ") + " 已开";
  }
  async function setClientOptions() {
    if (savingClient || !state?.client_options) return;
    savingClient = true;
    $("auto-accept").disabled = $("quick-swap").disabled = true;
    const note = $("client-status");
    note.textContent = "正在应用设置…";
    try {
      const reply = await panelPost("client/settings",{
        auto_accept:$("auto-accept").checked, quick_swap:$("quick-swap").checked
      });
      accept(reply);
      note.textContent = state.mock ? "本次模拟设置已更新" : "已保存，即时生效";
      note.dataset.kind = "success";
    } catch (e) {
      note.textContent = e instanceof TypeError ? "未连接本地服务" : e.message;
      note.dataset.kind = "error";
    } finally {
      savingClient = false;
      reflectClient();
    }
  }
  $("auto-accept").onchange = $("quick-swap").onchange = setClientOptions;
  document.addEventListener("pilot-state",reflectClient);
  reflectClient();
  function cancelLoad() {
    const old = loading;
    loading = null;
    old?.abort();
  }
  function cancelTest() {
    const old = testing;
    testing = null;
    old?.abort();
    controls();
  }
  function resetSession() {
    ++epoch;
    dialog.dispatchEvent(new Event("pilot-settings-reset"));
    cancelLoad();
    cancelTest();
    requested = saving = false;
    saved = null;
    edited.clear();
    key.value = address.value = model.value = "";
    clear.checked = false;
    enabled.checked = !!state?.coach?.enabled;
    retry.hidden = true;
    result("");
    controls();
  }
  async function loadCoach() {
    if (!dialog.open || loading || saving || testing) return;
    const token = epoch;
    requested = true;
    const ctrl = loading = new AbortController();
    const active = () => token === epoch && loading === ctrl && dialog.open;
    retry.hidden = true;
    controls();
    result("正在读取本机设置，可直接填写。","pending");
    try {
      const current = await panelRequest("coach/settings", {
        headers:{"X-Pilot-Panel":"1"},signal:ctrl.signal
      });
      if (!active()) return;
      if (!current || typeof current.base_url !== "string" || typeof current.model !== "string" ||
          typeof current.enabled !== "boolean" || typeof current.has_key !== "boolean")
        throw Error("本机设置返回不完整。");
      if (current.panel_token) panelToken = current.panel_token;
      saved = {has_key:current.has_key};
      // Responses can arrive after the user starts typing. A newly supplied
      // credential must never be silently redirected to an old service.
      if (!edited.has(address) && !edited.has(key)) address.value = current.base_url;
      if (!edited.has(model)) model.value = current.model;
      if (!edited.has(enabled) && !clear.checked) enabled.checked = current.enabled;
      result(edited.size ? "已读取原设置，保留了刚才的输入。" : "");
    } catch (error) {
      if (!active()) return;
      retry.hidden = false;
      const detail = error instanceof TypeError || error instanceof SyntaxError ?
        "暂时无法读取本机设置。" : error.message;
      result(detail + " 可重新读取，或填写完整信息后直接保存。","error");
    } finally {
      if (token === epoch && loading === ctrl) {
        loading = null;
        controls();
      }
    }
  }
  retry.onclick = loadCoach;
  function showPage(name) {
    for (const tab of dialog.querySelectorAll("[data-page]")) {
      const active = tab.dataset.page === name;
      tab.setAttribute("aria-pressed", String(active));
      $(tab.dataset.page+"-section").hidden = !active;
    }
    dialog.scrollTop = 0;
    dialog.dispatchEvent(new CustomEvent("pilot-settings",{detail:name}));
    if (name === "api" && !requested) return loadCoach();
  }
  dialog.querySelectorAll("[data-page]").forEach(t=>t.onclick=()=>showPage(t.dataset.page));
  function openSettings(name = "client") {
    if (dialog.open) return;
    resetSession();
    $("client-status").textContent = "";
    reflectClient();
    dialog.showModal();
    return showPage(name);
  }
  $("settings").onclick = $("client-badge").onclick = () => openSettings("client");
  $("open-settings").onclick = () => openSettings("api");
  document.addEventListener("open-vision-settings", () => openSettings("vision"));
  $("show-update").onclick = () => openSettings("update");
  dialog.addEventListener("close", () => {
    // HTMLDialogElement queues close. It may belong to an earlier opening.
    if (!dialog.open) resetSession();
  });
  clear.onchange = () => {
    if (clear.checked) {
      enabled.checked = false;
      key.value = "";
    }
    controls();
  };
  form.addEventListener("input", event => {
    if (event.target === $("auto-open")) return;
    edited.add(event.target);
    if (testing) cancelTest();
    if (!saving) result("");
  });
  function prepareDraft() {
    const draft = readForm();
    // Do not save an empty/default form over an existing unread configuration.
    if (!saved && !(draft.base_url && draft.model && draft.api_key)) {
      result("原设置尚未读到，请填写地址、模型和密钥，或重新读取。","error");
      retry.hidden = false;
      return null;
    }
    cancelLoad();
    if (!saved) retry.hidden = false;
    return draft;
  }
  $("test-coach").onclick = async () => {
    if (saving || clear.checked) return;
    if (testing) {
      cancelTest();
      result("已取消测试。");
      return;
    }
    const draft = prepareDraft();
    if (!draft) return;
    const token = epoch;
    const ctrl = testing = new AbortController();
    controls();
    result("正在测试连接，可直接保存。");
    try {
      const response = await panelPost("coach/test",draft,ctrl.signal);
      if (token !== epoch || ctrl !== testing || !dialog.open) return;
      if (response.ok) result("连接成功 · 首次响应 " + response.latency_ms + " 毫秒", "success");
      else result(response.message || "连接失败，请检查设置。", "error");
    } catch (e) {
      if (token === epoch && ctrl === testing && dialog.open) failure(e);
    } finally {
      if (token === epoch && ctrl === testing) { testing = null; controls(); }
    }
  };
  form.onsubmit = async event => {
    event.preventDefault();
    if (saving || !dialog.open) return;
    const draft = prepareDraft();
    if (!draft) return;
    cancelTest();
    const token = epoch;
    saving = true;
    controls();
    result("正在保存…");
    try {
      const packet = await panelPost("coach/settings",draft);
      accept(packet);
      if (token !== epoch || !dialog.open) return;
      key.value = "";
      dialog.close();
      toast(packet.state.coach.enabled ? "设置已保存，AI 战术参谋已开启" : "设置已保存，AI 战术参谋已关闭");
    } catch (e) {
      if (token === epoch && dialog.open) {
        retry.hidden = false;
        failure(e);
      }
    } finally {
      if (token === epoch) { saving = false; controls(); }
    }
  };
})();
