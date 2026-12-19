"use strict";

(() => {
  const releases = "https://github.com/xejxivtelr9633/AramMayhem-Pilot/releases/";
  const toggle = $("auto-update"), check = $("check-update"), link = $("release-link");
  const notice = $("update-note"), status = $("update-status");
  let dismissed = "", pending = "", error = "";

  function render() {
    const u = state?.update;
    if (!u) return;
    const demo = state.mock;
    const valid = /^\d{1,5}\.\d{1,5}\.\d{1,5}$/.test(u.latest);
    const newer = !demo && valid && u.available && !u.failed;
    const calm = (state.phase === "IDLE" || state.phase === "POST_GAME") && !state.ready;
    notice.hidden = !(newer && calm && u.enabled && dismissed !== u.latest);
    const summary = newer ? "发现助手新版本 v" + u.latest : "";
    if ($("update-summary").textContent !== summary) $("update-summary").textContent = summary;

    $("update-current").textContent = "v" + u.current;
    $("update-latest").textContent = valid && !demo ? "v" + u.latest : "—";
    $("update-latest").dataset.new = String(Boolean(newer));
    if (pending !== "settings") toggle.checked = !demo && u.enabled;
    toggle.disabled = demo || !!pending;
    check.disabled = demo || !!pending || u.checking;
    const busy = u.checking || pending === "check";
    check.textContent = busy ? "检查中…" : "立即检查";
    $("update-time").textContent = demo || !u.checked_at ? "" :
      "上次成功检查 · " + new Date(u.checked_at * 1000).toLocaleString("zh-CN", {hour12:false});

    link.hidden = demo || busy || !(newer || u.failed);
    if (link.hidden) link.removeAttribute("href");
    else {
      // Never use a URL, title or HTML supplied by a release response.
      link.href = releases + (newer ? "tag/v" + u.latest : "latest");
      link.textContent = newer ? "查看新版并下载" : "打开发布页";
    }

    let message, kind = "";
    if (demo) message = "演示模式不检查程序更新。";
    else if (error) { message = error; kind = "error"; }
    else if (pending === "settings") message = "正在保存设置…";
    else if (busy) message = "正在查询 GitHub 正式版…";
    else if (u.failed) {
      kind = "error";
      message = "暂时无法确认最新版本。可稍后重试或查看发布页。";
    } else if (newer) {
      kind = "success";
      message = "发现新版 v" + u.latest + "。下载并核对文件后，退出助手，替换原来的 EXE 即可。";
    } else if (valid) {
      kind = "success";
      message = u.latest === u.current ? "已是最新正式版。" : "当前版本高于最新正式版。";
    } else message = u.enabled ? "尚未检查，助手将在后台查询。" : "已关闭自动检查，仍可手动检查。";
    if (status.textContent !== message) status.textContent = message;
    status.dataset.kind = kind;
  }

  async function submit(action, body) {
    if (pending || state?.mock || !state?.update) return;
    pending = action;
    error = "";
    render();
    try {
      accept(await panelPost("update/" + action, body));
    } catch (e) {
      error = e instanceof TypeError ? "未连接本地服务，请稍后重试。" : e.message;
    } finally {
      pending = "";
      render();
    }
  }

  toggle.onchange = () => submit("settings", {enabled:toggle.checked});
  check.onclick = () => submit("check", {});
  $("dismiss-update").onclick = () => {
    dismissed = state.update.latest;
    render();
  };
  document.addEventListener("pilot-state", render);
  $("coach-settings").addEventListener("pilot-settings", event => {
    if (event.detail === "update") { error = ""; render(); }
  });
  render();
})();
