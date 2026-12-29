"use strict";

(() => {
  const releases = "https://github.com/xejxivtelr9633/AramMayhem-Pilot/releases/";
  const toggle = $("auto-update"), check = $("check-update"), link = $("release-link");
  const notice = $("update-note"), status = $("update-status");
  const download = $("download-update"), cancel = $("cancel-update"), install = $("install-update");
  const proxy = $("update-proxy"), bridge = window.chrome?.webview;
  const errors = {
    metadata:"无法从 GitHub 获取校验信息。请稍后重试。",
    changed:"发布版本已变化，请重新检查。",
    unverified:"正式版缺少有效的校验信息或文件过大，已停止更新。",
    source:"下载跳转到了未授权的地址，已停止更新。",
    integrity:"文件大小、格式或 SHA-256 不匹配，已停止更新。",
    network:"下载中断，请重试或切换下载来源。",
    space:"磁盘空间不足，请腾出空间后重试。",
    folder:"无法写入程序目录。请将助手移到有写入权限的文件夹再试。",
    service:"暂时无法确认本地助手状态，请稍后重试。",
    timeout:"更新进程响应超时，请重试。"
  };
  const mb = bytes => (bytes / 1048576).toFixed(1);
  let desktop = false, job = {}, waiting = 0;
  let dismissed = "", pending = "", error = "";

  function render() {
    const u = state?.update;
    if (!u) return;
    const demo = state.mock;
    const valid = /^\d{1,5}\.\d{1,5}\.\d{1,5}$/.test(u.latest);
    const newer = !demo && valid && u.available && !u.failed;
    const calm = (state.phase === "IDLE" || state.phase === "POST_GAME") && !state.ready && !state.live;
    const active = !demo && job.stage && !["cancelled","error"].includes(job.stage);
    const ready = active && ["ready","blocked"].includes(job.stage);
    const installing = active && job.stage === "preparing";
    const blocked = !calm || state.sync?.running || job.version !== u.latest || !newer;
    const percent = job.total ? Math.floor(100 * job.done / job.total) : 0;
    notice.hidden = !(newer && calm && (u.enabled || active) && dismissed !== u.latest);
    const summary = ready ? "新版 v" + job.version + " 已就绪" :
      active ? "正在准备新版 v" + job.version + (job.total ? " · " + percent + "%" : "") :
      newer ? "发现助手新版本 v" + u.latest : "";
    if ($("update-summary").textContent !== summary) $("update-summary").textContent = summary;

    $("update-current").textContent = "v" + u.current.replace(/b(\d+)$/, " 测试版 $1");
    $("update-latest").textContent = valid && !demo ? "v" + u.latest : "—";
    $("update-latest").dataset.new = String(Boolean(newer));
    if (pending !== "settings") toggle.checked = !demo && u.enabled;
    toggle.disabled = demo || !!pending || !!active;
    check.hidden = !!active;
    check.disabled = demo || !!pending || u.checking || !!active || !!waiting;
    const busy = u.checking || pending === "check";
    check.textContent = busy ? "检查中…" : "立即检查";
    $("update-time").textContent = demo || !u.checked_at ? "" :
      "上次成功检查 · " + new Date(u.checked_at * 1000).toLocaleString("zh-CN", {hour12:false});

    link.hidden = demo || busy || !!active || !(newer || u.failed);
    if (link.hidden) link.removeAttribute("href");
    else {
      // Never use a URL, title or HTML supplied by a release response.
      link.href = releases + (newer ? "tag/v" + u.latest : "latest");
      link.textContent = desktop || !newer ? "查看发布页" : "查看新版并下载";
    }

    download.hidden = $("update-route").hidden = !desktop || !newer || !!active || busy;
    download.disabled = !!pending || !!waiting;
    download.textContent = job.stage === "error" ? "重试下载" : "下载更新";
    cancel.hidden = !active || installing;
    cancel.disabled = !!waiting || job.stage === "cancelling";
    cancel.textContent = ready ? "放弃更新" : "取消下载";
    install.hidden = !(ready || installing);
    install.disabled = !ready || blocked || !!waiting;
    install.textContent = installing ? "正在重启…" : "重启并更新";
    $("update-transfer").hidden = !active || !job.total;
    $("update-progress").value = percent;
    $("update-percent").textContent = percent + "%";

    let message, kind = "";
    if (demo) message = "演示模式不检查程序更新。";
    else if (error) { message = error; kind = "error"; }
    else if (installing) message = "正在备份旧版并复核更新包，请稍候…";
    else if (ready) {
      kind = "success";
      message = "新版 v" + job.version + " 已通过 SHA-256 校验。";
      if (job.version !== u.latest || !newer) message += "版本信息已变化，请放弃本次更新并重新检查。";
      else if (state.sync?.running) message += "数据同步完成后可重启。";
      else if (!calm) message += "请在空闲或结算时重启。";
      else if (job.stage === "blocked") message += "上次重启已暂缓，现在可重试。";
      else message += "重启后保留设置和游戏数据。";
    }
    else if (job.stage === "checking") message = "正在核对 GitHub 官方版本和校验信息…";
    else if (job.stage === "cancelling") message = "正在取消更新…";
    else if (job.stage === "progress") message = (job.source === "proxy" ? "GH-Proxy" : "GitHub") +
      " 下载中 · " + mb(job.done) + " / " + mb(job.total) + " MB";
    else if (job.stage === "verifying") message = "下载完成，正在校验文件和 SHA-256…";
    else if (pending === "settings") message = "正在保存设置…";
    else if (busy) message = "正在查询 GitHub 正式版…";
    else if (u.failed) {
      kind = "error";
      message = "暂时无法确认最新版本。可稍后重试或查看发布页。";
    } else if (job.stage === "error" && job.version === u.latest) {
      kind = "error";
      message = (errors[job.code] || "更新进程未能完成，请重试。") + " 当前版本未更改。";
    } else if (job.stage === "cancelled" && job.version === u.latest) {
      message = "已取消更新，继续使用当前版本。";
    } else if (newer) {
      kind = "success";
      message = "发现新版 v" + u.latest + (desktop ?
        "。下载后自动校验 SHA-256，确认重启后安装。" :
        "。请在发布页下载并核对文件，退出助手后替换原 EXE。");
    } else if (valid) {
      kind = "success";
      message = /b\d+$/.test(u.current) ? "正在使用测试版。自动更新只检查正式版。" :
        u.latest === u.current ? "已是最新正式版。" : "当前版本高于最新正式版。";
    } else message = u.enabled ? "尚未检查，助手将在后台查询。" : "已关闭自动检查，仍可手动检查。";
    if (status.textContent !== message) status.textContent = message;
    status.dataset.kind = kind;
  }

  async function submit(action, body) {
    if (pending || state?.mock || !state?.update) return;
    pending = action;
    error = "";
    if (action === "check") job = {};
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

  // The bridge accepts only a version and a fixed source, never a path or URL.
  function command(name) {
    if (waiting || !desktop || state?.mock) return;
    error = "";
    waiting = setTimeout(() => {
      waiting = 0;
      error = "窗口未确认更新请求，请重新打开设置。";
      render();
    },4000);
    render();
    bridge.postMessage("upgrade-" + name);
  }
  document.addEventListener("pilot-upgrade", ({detail}) => {
    if (detail === "idle") job = {};
    else {
      const [version,source,stage,a,b] = detail.split(":");
      if (!/^\d{1,5}\.\d{1,5}\.\d{1,5}$/.test(version) || !["github","proxy"].includes(source)) return;
      job = {version,source,stage,code:a};
      if (stage === "progress" && Number(b)>0 && Number(a)>=0 && Number(a)<=Number(b)) {
        job.done = Number(a);
        job.total = Number(b);
      }
      if (stage === "ready") dismissed = "";
    }
    clearTimeout(waiting);
    waiting = 0;
    desktop = true;
    error = "";
    render();
  });
  download.onclick = () => {
    if (download.hidden || download.disabled) return;
    dismissed = "";
    command((proxy.checked ? "proxy:" : "github:") + state.update.latest);
  };
  install.onclick = () => { if (!install.hidden && !install.disabled) command("install"); };
  cancel.onclick = () => { if (!cancel.hidden && !cancel.disabled) command("cancel"); };
  toggle.onchange = () => submit("settings", {enabled:toggle.checked});
  check.onclick = () => submit("check", {});
  $("dismiss-update").onclick = () => {
    dismissed = state.update.latest;
    render();
  };
  document.addEventListener("pilot-state", render);
  $("coach-settings").addEventListener("pilot-settings", event => {
    if (event.detail === "update") {
      error = "";
      if (waiting) bridge.postMessage("upgrade-status");
      render();
    }
  });
  bridge?.postMessage("upgrade-status");
  render();
})();
