"use strict";
(() => {
  const dialog = $("coach-settings"), calibration = $("calibration");
  const image = $("cal-image"), zoom = $("cal-zoom"), hudCount = $("cal-count");
  const enabled = $("vision-on"), record = $("record-on"), ocr = $("ocr-on");
  const cardScores = $("card-scores-on");
  const damage = $("death-recap-on");
  const number = value => Number.isSafeInteger(value) ? value.toLocaleString("zh-CN") : "—";
  const recapHints = {
    waiting:"等待下一次阵亡。", reading:"正在核对金色本人行的伤害…",
    paused:"切回游戏后继续读取。", covered:"请移开挡住左上角死亡回放的窗口。",
    hidden:"未读到自己的数字，请在游戏左上角展开死亡回放并保持无遮挡。",
    missed:"这次未读到伤害，未计入累计。", display:"请检查游戏显示器编号和无边框模式。",
    permission:"无法确认游戏窗口，请检查游戏和助手的启动权限是否一致。",
    missing:"缺少 Windows 文字识别语言包，请在系统语言选项中安装。",
    unavailable:"系统文字识别或画面采集不可用，请检查 Windows 设置。",
    mock:"模拟模式不读取屏幕。"
  };
  function renderDamage(data) {
    const panel = $("damage-panel");
    const d = data?.phase === "IN_GAME" && data.damage;
    panel.hidden = !d;
    if (!d) {
      panel.open = false;
      for (const id of ["damage-current","damage-total","damage-count","damage-status","damage-history"]) {
        $(id).replaceChildren();
      }
      return;
    }
    $("damage-current").textContent = number(d.current);
    $("damage-total").textContent = number(d.records.length ? d.total : null);
    $("damage-count").textContent = "已记 " + d.records.length + "/" + d.deaths;
    $("damage-status").textContent = [recapHints[d.status],
      d.best != null && "单次最高 " + number(d.best)].filter(Boolean).join(" ");
    $("damage-history").innerHTML = d.records.map(row => {
      const seconds = Number(row.seconds);
      const at = Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2,"0");
      return "<li><span>第 " + Number(row.death) + " 次阵亡</span><time>" + at +
        "</time><strong>" + number(row.damage) + "</strong></li>";
    }).join("");
  }
  let epoch = 0, profile = null, marks = {}, kind, points = [], bitmap = null;
  let busy = false, confirmClear = false;
  let reading = null;
  const statusLabels = {
    off:"海克斯识别", waiting:"等待对局", active:"识别中", panel:"识别中 · 助手前台",
    mock:"模拟识别", loading:"正在载入图标"
  };
  function ocrHint(status) {
    const target = $("ocr-status");
    const warnings = {
      missing:"缺少简体中文 OCR 语言包，当前仅匹配图标。请在 Windows 语言选项中安装中文文字识别。",
      unavailable:"系统文字识别暂不可用，已回退到图标匹配。"
    };
    const warning = enabled.checked && ocr.checked && warnings[status];
    target.dataset.warning = warning ? "true" : "false";
    target.textContent = warning || (!enabled.checked ? "开启选项识别后生效" :
      !ocr.checked ? "仅匹配图标" : state?.mock ? "模拟模式不调用文字识别" :
      status==="ready" ? "简体中文识别可用" : "按需调用系统文字识别");
  }
  function renderVision(data) {
    renderDamage(data);
    const v = data?.vision || {};
    const iconOnly = ["missing","unavailable"].includes(v.ocr_status);
    const issue = visionIssues[v.status];
    const reading = ["active","panel"].includes(v.status);
    $("vision-status").textContent = v.status==="panel" && v.auto_record ?
      "识别中 · 回游戏核对" : iconOnly && reading ?
      "识别中 · 仅图标" : v.status==="active" && v.auto_record ?
      "识别中 · 自动记录" : issue?.[0] || statusLabels[v.status] || "海克斯识别";
    $("vision-status").title = issue?.[1] || (v.status==="panel" ?
      "正在识别可见卡片，切回游戏后核对已选图标" : "海克斯识别设置");
    setNotice("vision-issue",issue?.[1]);
    $("vision-status").dataset.mode = v.status || "off";
    $("record-warning").hidden = !v.record_warning;
    if (profile) ocrHint(v.ocr_status);
  }
  document.addEventListener("pilot-state", e=>renderVision(e.detail));
  renderVision(state);
  $("vision-status").onclick = () => document.dispatchEvent(new Event("open-vision-settings"));
  function note(text, kind="") {
    $("vision-note").textContent = text;
    $("vision-note").dataset.kind = kind;
    if (text && dialog.open && !$("vision-section").hidden)
      $("vision-note").scrollIntoView({block:"nearest"});
  }
  function reflect() {
    $("vision-fields").disabled = busy || !profile;
    $("save-vision").disabled = busy || !profile;
    record.disabled = !enabled.checked;
    cardScores.disabled = !enabled.checked;
    ocr.disabled = !enabled.checked;
    ocrHint(state?.vision?.ocr_status || profile?.ocr_status);
    if (record.disabled) record.checked = false;
    for (const k of ["cards","hud"]) {
      const fixed = profile?.[k+"_calibrated"] && !marks["reset_"+k];
      $(k+"-profile").textContent = marks[k] ? "新坐标待保存" :
        fixed ? "已校准" : k==="cards" ? "自动定位卡框" : "选后扫描左下区域";
    }
    $("vision-mode").textContent = state?.mock ? "模拟模式不读取屏幕" : "仅本机处理，不上传画面";
  }
  enabled.onchange = reflect;
  ocr.onchange = reflect;
  function showHistory(rows) {
    confirmClear = false;
    $("clear-history").textContent = "清空记录";
    $("clear-history").hidden = !rows.length;
    $("recent-picks").innerHTML = rows.map(row =>
      '<div><b>'+escapeHTML(row.hero)+'</b><small>'+escapeHTML(row.date)+
      '</small><p>'+escapeHTML(row.cards.join(" · "))+'</p></div>'
    ).join("") || '<p class="api-hint">开启自动记录后，本机保留最近 10 局的英雄和海克斯，不记录账号或截图。</p>';
  }
  async function load() {
    if (busy || !dialog.open) return;
    const token = ++epoch;
    reading?.abort();
    reading = new AbortController();
    const opts = {signal:reading.signal};
    marks = {};
    busy = true;
    profile = null;
    reflect();
    $("retry-vision").hidden = true;
    note("正在读取识别设置…");
    $("clear-history").hidden = true;
    $("recent-picks").textContent = "正在读取历史…";
    // History is supplementary. A pending disk write must not block the controls.
    panelRequest("vision/history",opts).then(rows => {
      if (token===epoch && dialog.open) showHistory(rows);
    }).catch(()=>{
      if (token===epoch && dialog.open) $("recent-picks").textContent = "暂时无法读取记录。";
    });
    try {
      const data = await panelRequest("vision/settings",opts);
      if (token !== epoch || !dialog.open) return;
      profile = data;
      enabled.checked = data.enabled;
      cardScores.checked = data.show_card_scores !== false;
      ocr.checked = data.windows_ocr !== false;
      record.checked = data.auto_record;
      damage.checked = !!data.death_recap;
      $("monitor-id").value = data.monitor;
      note("");
    } catch {
      if (token===epoch && dialog.open) {
        $("retry-vision").hidden = false;
        note("暂时无法读取识别设置，请重试。","error");
      }
    }
    finally { if (token===epoch) { busy = false; reflect(); } }
  }
  $("retry-vision").onclick = load;
  dialog.addEventListener("pilot-settings", event=>{
    if (event.detail==="vision" && !profile && !busy) load();
  });
  dialog.addEventListener("pilot-settings-reset", () => {
    ++epoch;
    reading?.abort();
    reading = null;
    busy = false;
    profile = null;
    marks = {};
    $("recent-picks").replaceChildren();
    $("cal-file").value = "";
    if (calibration.open) calibration.close();
  });
  $("clear-history").onclick = async () => {
    if (!confirmClear) {
      confirmClear = true;
      $("clear-history").textContent = "再点一次确认清空";
      return;
    }
    const token = epoch;
    try {
      const rows = await panelPost("vision/history/clear",{});
      if (token!==epoch || !dialog.open) return;
      showHistory(rows);
      note("已清空本机记录。本局的已选槽位保留。","success");
    } catch { if(token===epoch && dialog.open) note("未能确认清空记录，请重新打开设置核对。","error"); }
  };
  $("save-vision").onclick = async () => {
    if (busy || !profile) return;
    const monitor = Number($("monitor-id").value);
    if (!Number.isInteger(monitor) || monitor<1 || monitor>16) {
      note("请填写 1 到 16 的显示器编号。","error");
      return;
    }
    const token = epoch;
    busy = true;
    reflect();
    note("正在应用识别设置…");
    try {
      const next = await panelPost("vision/settings",{
        enabled:enabled.checked, auto_record:record.checked, windows_ocr:ocr.checked,
        show_card_scores:cardScores.checked, death_recap:damage.checked, monitor, ...marks
      });
      accept(next);
      if (token!==epoch) return;
      dialog.close();
      toast(state.mock ? "模拟模式只显示样例，不读取屏幕" :
        damage.checked ? "已启用阵亡伤害记录，请保持左上角死亡回放可见" :
        !enabled.checked ? "已关闭画面识别" : record.checked ?
          "已开启海克斯识别和自动记录" : "已开启海克斯识别，请手动确认已选项");
    } catch (e) {
      if (token===epoch) note(e instanceof TypeError ? "未连接本地服务" : e.message,"error");
    } finally { if (token===epoch) { busy = false; reflect(); } }
  };

  // Screenshots never leave this JavaScript context. Only numeric points go to the service.
  function redraw() {
    if (!bitmap) return;
    const hud = kind==="hud", count = hud ? Number(hudCount.value) : 3;
    const edge = hud ? "第一个已选图标" : "中间海克斯图标";
    const num = points.length;
    let step = num<count ? (hud ? "点"+(num<3?"上":"下")+"排从左数第 "+(num%3+1)+" 格中心，空位也要标记" :
      "从左往右，点击第 "+(num+1)+" 张卡的图标中心") : "点击"+edge+"的右边缘，不含外框";
    let valid = false;
    if (num===count+1) {
      const size = 2*(points[count][0]-points[hud?0:1][0]);
      valid = size >= 8 && size <= image.height * (hud ? 0.13 : 0.34);
      step = valid ? "已标记 "+count+" 个图标，边长约 "+size+" 像素。核对后使用坐标。" :
        "图标宽度不合理，请撤销后重新标记右边缘。";
    }
    $("cal-step").textContent = step;
    $("cal-use").disabled = !valid;
    $("cal-undo").disabled = !num;
    const ctx = image.getContext("2d");
    ctx.drawImage(bitmap,0,0);
    const scale = image.width / Math.max(1,image.getBoundingClientRect().width);
    const side = valid ? 2*(points[count][0]-points[hud?0:1][0]) : 0;
    points.forEach(([x,y],i) => {
      ctx.strokeStyle = i<count ? "#55f2c6":"#ffd37b";
      ctx.lineWidth = scale*1.6;
      if (side && i<count) ctx.strokeRect(x-side/2,y-side/2,side,side);
      ctx.beginPath();
      ctx.arc(x,y,5*scale,0,Math.PI*2);
      ctx.fillStyle = "#122233";
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = ctx.strokeStyle;
      ctx.font = "bold "+(13*scale)+"px sans-serif";
      if (i<count) ctx.fillText(String(i+1),x+7*scale,y-6*scale);
    });
  }
  function point(event) {
    const r = image.getBoundingClientRect();
    return [
      Math.min(image.width-1,Math.max(0,Math.round((event.clientX-r.left)*image.width/r.width))),
      Math.min(image.height-1,Math.max(0,Math.round((event.clientY-r.top)*image.height/r.height)))
    ];
  }
  image.onpointermove = e => {
    if (!bitmap) return;
    const [x,y] = point(e), ctx = zoom.getContext("2d");
    zoom.hidden = false;
    zoom.style.left = x>image.width/2 ? "6px" : "auto";
    zoom.style.right = x>image.width/2 ? "auto" : "6px";
    ctx.clearRect(0,0,148,148);
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(bitmap,x-30,y-30,60,60,0,0,148,148);
    ctx.fillStyle = "#52ffbf";
    ctx.fillRect(74,0,1,148);
    ctx.fillRect(0,74,148,1);
  };
  image.onpointerleave = () => { zoom.hidden = true; };
  hudCount.onchange = () => {
    points = points.slice(0,4);
    redraw();
  };
  image.onclick = e => {
    if (bitmap && points.length<(kind==="hud"?Number(hudCount.value)+1:4)) { points.push(point(e)); redraw(); }
  };
  $("cal-undo").onclick = () => {points.pop(); redraw();};
  $("cal-use").onclick = () => {
    if ($("cal-use").disabled) return;
    marks[kind] = {width:image.width,height:image.height,points:points.slice()};
    delete marks["reset_"+kind];
    calibration.close();
    reflect();
    note("已标记，请点击「保存并应用」。","success");
  };
  calibration.addEventListener("close",()=>{
    bitmap?.close();
    bitmap = null;
    image.width = image.height = 1;
    zoom.hidden = true;
    zoom.getContext("2d").clearRect(0,0,148,148);
    points = [];
    $("cal-file").value = "";
  });
  document.querySelectorAll("[data-calibrate]").forEach(button=>button.onclick=()=>{
    kind = button.dataset.calibrate;
    $("cal-file").value = "";
    $("cal-file").click();
  });
  document.querySelectorAll("[data-default]").forEach(button=>button.onclick=()=>{
    const target = button.dataset.default;
    delete marks[target];
    marks["reset_"+target] = true;
    reflect();
    note("将恢复默认定位，点击保存后生效。");
  });
  $("cal-file").onchange = async e => {
    const file = e.target.files[0], token = epoch;
    if (!file) return;
    if (!["image/png","image/jpeg","image/webp"].includes(file.type) || file.size>25*1024*1024) {
      note("请选择小于 25 MB 的 PNG、JPG 或 WebP 截图。","error");
      return;
    }
    try {
      const decoded = await createImageBitmap(file);
      if (token!==epoch) { decoded.close(); return; }
      if (decoded.width<256 || decoded.height<128 || decoded.width*decoded.height>42000000) {
        decoded.close();
        throw Error();
      }
      bitmap = decoded;
      points = [];
      image.width = bitmap.width;
      image.height = bitmap.height;
      hudCount.hidden = kind!=="hud";
      hudCount.value = "6";
      $("cal-title").textContent = kind==="hud" ? "校准底部已选栏" : "校准三个海克斯选项";
      calibration.showModal();
      redraw();
    } catch { note("无法打开这张截图，请选择完整游戏画面。","error"); }
  };
})();
