"use strict";

(() => {
  const D = PartyData, $p = key => document.getElementById("party-" + key);
  const modal = $p("dialog");
  const format = n => n == null ? "—" : n.toLocaleString("zh-CN");
  const digits = value => value.normalize("NFKC").replace(/[\s-]/g,"");
  const text = (tag,value,cls) => {
    const node = document.createElement(tag);
    node.textContent = value;
    if (cls) node.className = cls;
    return node;
  };
  let frame = state, mode = "create", internet = true, link, busy = false, profile, saving = false;
  let rotation, page = 0, lastView = "", leaveUntil = 0;
  $p("name").value = "玩家" + String(crypto.getRandomValues(new Uint16Array(1))[0]%10000).padStart(4,"0");
  for (let n=2;n<=10;n++) $p("capacity").add(new Option(n+" 人",String(n)));
  $p("capacity").value = "5";

  function note(message = "",error = false) {
    $p("result").textContent = message;
    $p("result").classList.toggle("error",error);
    $p("result").hidden = !message;
    if (error && modal.open) $p("result").scrollIntoView({block:"nearest"});
  }
  function preview() {
    const rate = D.factor($p("rate").value);
    const observed = frame?.damage?.records?.length;
    const total = observed ? frame.damage.total : 10000;
    $p("preview").textContent = !rate ? "系数范围 0.01～10，最多两位小数。" :
      (observed ? "本局折算　" : "示例　") + format(total) + " × " + rate/100 +
      " = " + format(D.scale(total,rate)) + "　仅改变房间显示";
  }
  async function adapters() {
    if (internet || mode!=="create") return;
    const select = $p("address");
    try {
      const {addresses} = await panelPost("party/interfaces",{});
      const selected = select.value;
      select.replaceChildren(...addresses.map(ip => new Option(ip,ip)));
      if (addresses.includes(selected)) select.value = selected;
      if (!addresses.length) select.add(new Option("未找到可用的网卡",""));
    } catch {
      select.replaceChildren(new Option("请重新打开面板",""));
    }
  }
  function recordState() {
    const enabled = frame?.vision?.death_recap;
    $p("record").textContent = enabled ? "本机已开启阵亡伤害记录" : "本机未开启阵亡伤害记录";
    $p("record-switch").textContent = enabled ? "记录设置" : "开启记录";
    $p("record-switch").disabled = saving || busy || !frame || frame.mock;
    if (frame?.mock) $p("record").textContent = "模拟模式不读取游戏画面";
    $p("hint").textContent = !enabled ? "未开启本人伤害记录，仍可查看队友。" :
      frame?.phase === "IN_GAME" ? "阵亡回放识别成功后更新，仅统计已记录的伤害。" :
      "等待成员进入对局，每局单独统计。";
  }
  function reflect() {
    const room = !!link?.ready, creating = mode === "create";
    $p("modes").hidden = room;
    $p("network").hidden = room;
    $p("online").setAttribute("aria-pressed",String(internet));
    $p("lan").setAttribute("aria-pressed",String(!internet));
    $p("privacy").textContent = (internet ?
      "成员直连房主。PeerJS 协助配对，小米和 Cloudflare 的 STUN 服务协助获取网络地址。只交换连接信息，直连失败不走中继。" :
      "只在可信局域网内查找房间，成员直连房主。双方请选择局域网直连。") +
      "房间内共享昵称、系数、折算伤害与记录状态。请勿公开组队码。";
    $p("create").setAttribute("aria-pressed",String(creating));
    $p("join").setAttribute("aria-pressed",String(!creating));
    $p("connect").hidden = room || creating;
    $p("host").hidden = !creating;
    $p("adapter").hidden = room || internet;
    $p("room").hidden = !room;
    $p("leave").hidden = !(room || busy);
    $p("leave").textContent = !room ? "取消" : creating ? "解散房间" : "退出房间";
    $p("fields").disabled = busy || saving;
    $p("submit").disabled = busy || saving;
    $p("submit").textContent = busy ? (room ? "应用中…" : "正在连接…") :
      room ? "应用设置" : creating ? "创建房间" : "加入房间";
    if (room) {
      $p("invite").value = link.auth.code;
      $p("role").textContent = (internet ? "异地直连" : "局域网直连") +
        (creating ? " · 房主" : " · 已加入");
      $p("occupancy").textContent = link.members.length + " / " + link.capacity + " 人";
    }
    preview();
    recordState();
  }
  function open() {
    if (modal.open) return;
    if (!link && mode === "create") adapters();
    if (link?.ready) {
      $p("capacity").value = String(link.capacity);
      $p("name").value = profile.name;
      $p("rate").value = (profile.rate/100).toFixed(2);
    }
    leaveUntil = 0;
    if (!busy) note();
    reflect();
    modal.showModal();
    if (!link && mode === "join") $p("code").focus();
  }

  function mini(rows) {
    const strip = $("mini-strip"), box = $("mini-party");
    const active = !!link?.ready && frame?.phase === "IN_GAME" && frame.live &&
      !!frame.build?.champion && !frame.offers?.some(group => group.length);
    if (!active) {
      strip.classList.remove("party-active");
      box.hidden = true;
      box.replaceChildren();
      return;
    }
    const size = window.innerWidth < 367 ? 1 : window.innerWidth >= 550 ? 3 : 2;
    const hasRecap = !!frame.damage;
    const index = page % (Math.ceil(rows.length/size) + Number(hasRecap));
    // Rotate within the original status row so the build and reroll UI keep their positions.
    const show = !(hasRecap && index === 0);
    strip.classList.toggle("party-active",show);
    box.hidden = !show;
    if (!show) return;
    const start = (index - Number(hasRecap))*size;
    const items = [text("small","组队折算")];
    for (const row of rows.slice(start,start+size)) {
      const entry = text("span","");
      entry.append(text("i",row.id === link.auth.id ? "我" : row.name),
        text("b",row.total == null ? D.labels[row.status] : format(row.total)));
      items.push(entry);
    }
    box.replaceChildren(...items);
  }
  function paint() {
    const room = !!link?.ready;
    $p("board").hidden = !room;
    $p("open").classList.toggle("in-room",room);
    $p("badge").textContent = room ? "组队 " + link.members.length + "/" + link.capacity :
      busy ? "连接中…" : "组队";
    if (!room) {
      clearInterval(rotation);
      rotation = null;
      lastView = "";
      page = 0;
      $p("rows").replaceChildren();
      $p("invite").value = $p("warning").textContent = "";
      mini([]);
      return;
    }
    const rows = D.sorted(link.members);
    if (!rotation) rotation = setInterval(() => {
      if (link?.ready && document.body.classList.contains("compact")) {
        ++page;
        mini(D.sorted(link.members));
      }
    },3500);
    $p("count").textContent = $p("occupancy").textContent =
      link.members.length + " / " + link.capacity + " 人";
    $p("warning").textContent = link.warning;
    $p("warning").hidden = !link.warning;
    mini(rows);
    const signature = JSON.stringify(rows);
    if (lastView === signature) return;
    lastView = signature;
    const top = rows[0].total || 1;
    $p("rows").replaceChildren(...rows.map((row,i) => {
      const own = row.id === link.auth.id;
      const tr = document.createElement("tr");
      if (own) tr.className = "party-me";
      const first = text("td",""), alias = text("div",""), name = text("b",row.name);
      name.title = row.name;
      alias.append(text("i",i+1),name);
      if (row.id === "host" || own) alias.append(text("small",own ? "我" : "房主"));
      first.append(alias);
      const count = row.count + "/" + row.deaths;
      const status = D.labels[row.status];
      if (row.current == null) first.append(text("small",status));
      const total = text("td",format(row.total));
      if (row.total != null) total.style.setProperty("--share",Math.round(100*row.total/top)+"%");
      const recent = text("td",format(row.current));
      recent.title = status;
      const records = text("td",count);
      records.title = "已识别 " + row.count + " 次，共阵亡 " + row.deaths + " 次";
      tr.append(first,text("td","×"+row.rate/100),recent,total,records);
      return tr;
    }));
  }

  function settings() {
    modal.close();
    document.dispatchEvent(new Event("open-vision-settings"));
  }
  $p("record-switch").onclick = async () => {
    if (frame?.vision?.death_recap) return settings();
    if (saving || busy) return;
    saving = true;
    reflect();
    try {
      const {enabled,auto_record,windows_ocr,show_card_scores,monitor} =
        await panelRequest("vision/settings");
      const packet = await panelPost("vision/settings",{
        enabled,auto_record,windows_ocr,show_card_scores,monitor,death_recap:true
      });
      accept(packet);
      note("已开启阵亡伤害记录。请保持游戏左上角回放可见。");
    } catch { note("未能开启记录，请在「设置 → 海克斯识别」中检查。",true); }
    finally { saving = false; reflect(); }
  };
  $p("setup").onclick = settings;
  $p("open").onclick = $p("manage").onclick = open;
  $p("close").onclick = () => modal.close();
  $p("toggle").onclick = () => {
    const block = $p("scores");
    block.hidden = !block.hidden;
    $p("toggle").setAttribute("aria-expanded",String(!block.hidden));
  };
  for (const tab of ["create","join"]) $p(tab).onclick = () => {
    mode = tab;
    note();
    reflect();
    if (tab === "join") $p("code").focus();
    else adapters();
  };
  for (const tab of ["online","lan"]) $p(tab).onclick = () => {
    internet = tab === "online";
    note();
    reflect();
    adapters();
    if (mode==="join") $p("code").focus();
  };
  $p("code").addEventListener("paste",event=>{
    const raw = event.clipboardData?.getData("text/plain");
    if (!raw) return;
    // A long/legacy code must not be silently truncated into another room's code.
    const input = digits(raw);
    event.preventDefault();
    if (!/^[0-9]{6}$/.test(input)) {
      $p("code").value = "";
      return note("请粘贴 6 位数字组队码，双方需使用新版。",true);
    }
    $p("code").value = input;
    note();
  });
  $p("rate").oninput = preview;
  $p("copy").onclick = async () => {
    const field = $p("invite");
    field.select();
    try { await navigator.clipboard.writeText(field.value); }
    catch {
      if (!document.execCommand("copy")) return note("已选中组队码，请按 Ctrl+C 复制。");
    }
    note("已复制组队码，请只发给信任的队友。");
  };
  function reset(message="",error=false) {
    link?.close();
    link = null;
    busy = false;
    leaveUntil = 0;
    paint();
    reflect();
    note(message,error);
    if (error && !modal.open) toast(message);
  }
  $p("leave").onclick = () => {
    if (link?.ready && link.host && link.members.length>1 && Date.now()>leaveUntil) {
      leaveUntil = Date.now()+5000;
      note("解散将断开所有成员。请在 5 秒内再次点「解散房间」确认。",true);
      return;
    }
    const wasHost = link?.host, wasReady = link?.ready;
    reset(!wasReady ? "已取消连接。" : wasHost ? "房间已解散。" : "已退出房间。");
    $p("code").value = "";
    adapters();
  };
  $p("form").onsubmit = async event => {
    event.preventDefault();
    if (busy || saving) return;
    const name = D.nickname($p("name").value), rate = D.factor($p("rate").value);
    if (!name) return note("昵称限 1～12 个字，可用中文、字母、数字、点、空格和短横线。",true);
    if (!rate) return note("请输入 0.01～10 之间的系数，最多两位小数。",true);
    const capacity = Number($p("capacity").value);
    if (link?.ready) {
      const current = link;
      busy = true;
      leaveUntil = 0;
      reflect();
      try {
        if (current.host && capacity !== current.capacity) await current.resize(capacity);
        if (current !== link) return;
        profile = {name,rate};
        current.update(D.snapshot(frame,name,rate));
        note("已应用，房间会同步更新折算伤害。");
      } catch (e) { if (current === link) note(e.message,true); }
      finally { if (current === link) { busy=false; reflect(); } }
      return;
    }
    const code = digits($p("code").value);
    const address = $p("address").value;
    if (mode === "join" && !/^[0-9]{6}$/.test(code)) return note("请输入 6 位数字组队码。",true);
    if (mode === "create" && !internet && !address) return note("请先选择可用的局域网地址。",true);
    profile = {name,rate};
    busy = true;
    note(mode === "create" ? "正在创建房间…" : "正在与房主建立点对点连接…");
    const current = link = new PartyLink.Link(D.snapshot(frame,name,rate),() => {
      if (link !== current) return;
      if (busy && current.ready && $p("room").hidden) {
        busy = false;
        $p("capacity").value = String(current.capacity);
        $p("scores").hidden = false;
        $p("toggle").setAttribute("aria-expanded","true");
        note(current.host ? "房间已创建。复制组队码，邀请队友加入。" : "已直连房主，可关闭面板查看成员。");
        reflect();
      }
      paint();
    },e => { if (link === current) reset(e.message,true); });
    reflect();
    paint();
    try {
      await current.start(mode === "create" ? {op:mode,capacity,address,internet} : {op:mode,code,internet});
    } catch (e) {
      if (link === current) reset(e instanceof PartyLink.Problem ? e.message : "连接失败，请检查网络和 WebView2。",true);
    }
  };

  document.addEventListener("pilot-state",event => {
    frame = event.detail;
    if (link) link.update(D.snapshot(frame,profile.name,profile.rate));
    if (modal.open) preview();
    if (link || modal.open) recordState();
    if (link?.ready) mini(D.sorted(link.members));
  });
  document.addEventListener("pilot-disconnected",() => {
    if (!frame) return;
    frame = {...frame,live:false,damage:null};
    if (link) link.update(D.snapshot(frame,profile.name,profile.rate));
    mini([]);
  });
  window.addEventListener("resize",() => { if (link?.ready) mini(D.sorted(link.members)); });
  window.addEventListener("pagehide",() => reset());
})();
