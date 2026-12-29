"use strict";

// One data-only WebRTC channel per guest. Only SDP and seat leases use the
// rendezvous endpoint. The guest starts the connection, the host owns the board.
const PartyLink = (() => {
  const D = PartyData, CHANNEL = "pilot.damage.v1";
  const errors = Object.freeze({
    invalid:"组队请求无效，请确认大家使用相同版本。", code:"组队码有误，请重新粘贴。",
    capacity:"房间人数须为 2～10 人，含房主。", full:"房间已满，请联系房主调整人数。",
    expired:"房间已解散或组队码已失效。", occupied:"人数上限不能小于已加入和连接中的人数。",
    denied:"只有房主能调整房间。", busy:"配对正忙，请稍后重试。",
    sdp:"无法建立数据通道，请更新 WebView2 后重试。", gone:"对方已离开。",
    network:"无法联系房主，请核对组队码、网络和防火墙设置。",
    timeout:"未能与房主直连，请检查双方的专用网络防火墙和局域网设备隔离设置。",
    broker:"未能连接公共配对服务。请检查网络，或在同一局域网下选择局域网模式。",
    taken:"组队码已被占用，请重试。",
    direct:"当前网络无法直连房主。请双方更换网络后再试，助手不使用中继。",
    missing:"没有找到房间。请确认组队码和联网方式一致，房主仍在线。",
    collision:"局域网内有相同组队码，为避免误入，请让房主重新建房。",
    unsupported:"当前环境不支持点对点连接，请更新 WebView2。",
    closed:"房主已解散房间。", dropped:"与房主的直连已断开，请重新加入。",
    address:"当前没有可用的局域网地址，请检查网卡。",
    port:"无法创建房间。请检查所选网卡、端口是否可用或已有房间。",
    protocol:"双方的组队协议不一致，请更新到相同测试版。"
  });
  class Problem extends Error {
    constructor(code) {
      super(Object.hasOwn(errors,code) ? errors[code] : errors.network);
      this.code = code;
    }
  }

  async function signal(data) {
    let reply;
    try { reply = await panelPost("party/signal",data); }
    catch { throw new Problem("network"); }
    if (!reply || reply.error) throw new Problem(reply?.error || "network");
    return reply;
  }
  async function description(pc) {
    await pc.setLocalDescription();
    // A slow second STUN provider must not hold up a usable public candidate.
    await new Promise(resolve => {
      let grace;
      const finish = () => {
        clearTimeout(deadline);
        clearTimeout(grace);
        pc.onicecandidate = pc.onicegatheringstatechange = null;
        resolve();
      };
      const check = () => {
        if (pc.iceGatheringState === "complete" || pc.signalingState === "closed") finish();
        else if (!grace && pc.localDescription?.sdp.includes(" typ srflx ")) grace = setTimeout(finish,180);
      };
      const deadline = setTimeout(finish,3600);
      pc.onicecandidate = pc.onicegatheringstatechange = check;
      check();
    });
    const sdp = pc.localDescription?.sdp;
    if (!sdp || sdp.length > 8192) throw new Problem("sdp");
    return sdp;
  }

  class Link {
    constructor(profile, changed, failed) {
      this.profile = profile;
      this.changed = changed;
      this.failed = failed;
      this.closed = false;
      this.peers = new Map();
      this.refusals = new Map();
      this.members = [];
      this.warning = "";
      this.capacityRevision = 0;
      this.ready = false;
    }
    async start(options) {
      if (!window.RTCPeerConnection) throw new Problem("unsupported");
      this.host = options.op === "create";
      if (options.internet) {
        this.broker = new PartyDirect.Broker(this.host,{
          offer:(id,offer) => {
            if (this.closed || !this.ready || this.peers.has(id) || this.refusals.has(id)) return;
            const full = this.peers.size + 1 >= this.capacity;
            if (full && this.refusals.size >= 2) return;
            this.answer({id,offer,full});
          },
          answer:async sdp => {
            if (this.closed) return;
            try { await this.guest.setRemoteDescription({type:"answer",sdp}); }
            catch { this.fail(new Problem("protocol")); }
          },
          fail:code => this.fail(new Problem(code)),
          status:warning => { this.warning=warning; this.changed(); }
        });
      }
      delete options.internet;
      let pc;
      if (!this.host) {
        pc = this.guest = this.connection();
        const channel = pc.createDataChannel(CHANNEL,{ordered:true});
        options.sdp = await description(pc);
        if (this.closed) return;
        this.attach("host",pc,channel);
      }
      const reply = this.broker ? await this.broker.reserve(options.code) : await signal(options);
      this.auth = {code:reply.code,id:reply.id,token:reply.token};
      if (this.closed) {
        if (!this.broker) signal({...this.auth,op:"leave"}).catch(() => {});
        return;
      }
      this.capacity = this.broker ? options.capacity : reply.capacity;
      this.lastSignal = performance.now();
      if (this.host) {
        this.ready = true;
        this.broadcast();
      } else if (this.broker) {
        this.broker.sendDescription("OFFER",reply.id,options.sdp);
        this.waitAnswer = setTimeout(() => {
          if (!this.closed && !this.broker.closed) this.fail(new Problem("missing"));
        },12000);
      }
      this.ticker = setInterval(() => this.pulse(),4000);
      if (!this.broker) this.poll();
    }
    connection() {
      return new RTCPeerConnection({
        iceServers:this.broker ? [{urls:["stun:stun.miwifi.com:3478","stun:stun.cloudflare.com:3478"]}] : []
      });
    }
    async resize(capacity) {
      if (!this.host || this.closed) throw new Problem("denied");
      if (!Number.isInteger(capacity) || capacity<2 || capacity>10) throw new Problem("capacity");
      if (capacity < this.members.length) throw new Problem("occupied");
      if (this.broker) {
        if (capacity <= this.peers.size) throw new Problem("occupied");
        this.capacity = capacity;
        this.broadcast();
        return;
      }
      this.resizing = true;
      try {
        const result = await signal({...this.auth,op:"resize",capacity});
        if (this.closed) return;
        this.capacity = result.capacity;
        this.broadcast();
      } finally {
        this.capacityRevision++;
        this.resizing = false;
      }
    }
    async poll() {
      if (this.closed || (!this.host && this.answered)) return;
      let ms = this.host ? 1800 : 850;
      try {
        const revision = this.capacityRevision;
        const query = {...this.auth,op:"poll"};
        if (this.host) {
          query.active = [...this.peers].filter(([,p]) => p.row).map(([id]) => id);
        }
        const reply = await signal(query);
        if (this.closed) return;
        this.lastSignal = performance.now();
        if (this.host) {
          if (this.warning) { this.warning = ""; this.changed(); }
          const ids = new Set(reply.peers.map(p => p.id));
          for (const [id,p] of this.peers) {
            if (!ids.has(id)) this.remove(id,p,false);
          }
          if (reply.capacity !== this.capacity && !this.resizing && revision === this.capacityRevision) {
            this.capacity = reply.capacity;
            this.broadcast();
          }
          for (const peer of reply.peers) {
            if (!this.peers.has(peer.id) && peer.offer && D.memberID(peer.id) &&
                this.peers.size < 9) this.answer(peer);
          }
        } else if (reply.sdp) {
          await this.guest.setRemoteDescription({type:"answer",sdp:reply.sdp});
          this.answered = true;
          return;
        }
      } catch (e) {
        if (this.closed) return;
        if (e.code === "expired" || e.code === "protocol") return this.fail(e);
        if (performance.now() - this.lastSignal > (this.host ? 85000 : 20000)) {
          return this.fail(new Problem("network"));
        }
        if (this.host) {
          this.warning = "配对暂时中断，已直连的成员仍可同步。正在重试…";
          this.changed();
        }
        ms = 3000;
      }
      if (!this.closed) this.timer = setTimeout(() => this.poll(),ms);
    }
    async answer({id,offer,full=false}) {
      let p;
      try {
        const pc = this.connection();
        if (full) {
          // No seat or scoreboard access. Tell the joining peer directly without
          // placing room state or application messages on the public socket.
          const finish = () => {
            if (this.refusals.get(id)!==finish) return;
            clearTimeout(timer);
            this.refusals.delete(id);
            pc.close();
          };
          const timer = setTimeout(finish,14500);
          this.refusals.set(id,finish);
          pc.onconnectionstatechange = () => {
            if (["closed","failed","disconnected"].includes(pc.connectionState)) finish();
          };
          pc.ondatachannel = ({channel}) => {
            if (channel.label!==CHANNEL) return channel.close();
            channel.onclose = channel.onerror = finish;
            const reply = () => this.send({channel},{type:"full"});
            if (channel.readyState==="open") reply();
            else channel.onopen = reply;
          };
        } else {
          p = this.attach(id,pc);
          pc.ondatachannel = e => {
            if (p.channel || e.channel.label !== CHANNEL) return e.channel.close();
            this.bind(id,p,e.channel);
          };
        }
        await pc.setRemoteDescription({type:"offer",sdp:offer});
        const sdp = await description(pc);
        if (full ? !this.refusals.has(id) : this.peers.get(id) !== p) return;
        if (this.broker) this.broker.sendDescription("ANSWER",id,sdp);
        else await signal({...this.auth,op:"answer",peer:id,sdp});
      } catch {
        if (full) this.refusals.get(id)?.();
        if (p) this.remove(id,p);
      }
    }
    attach(id,pc,channel) {
      const p = {pc,received:performance.now(),sent:0,window:0,messages:0};
      this.peers.set(id,p);
      pc.onconnectionstatechange = () => {
        if (["closed","failed"].includes(pc.connectionState)) this.remove(id,p);
      };
      if (channel) this.bind(id,p,channel);
      return p;
    }
    bind(id,p,channel) {
      p.channel = channel;
      channel.onclose = channel.onerror = () => this.remove(id,p);
      const opened = () => {
        if (this.host && this.broker) this.send(p,{type:"ready"});
        if (!this.host && !this.broker) this.send(p,{type:"me",row:this.profile});
      };
      if (channel.readyState==="open") opened();
      else channel.onopen = opened;
      channel.onmessage = event => {
        if (this.closed || this.peers.get(id) !== p) return;
        const now = performance.now();
        if (now - p.window > 1000) { p.window = now; p.messages = 0; }
        const text = event.data;
        if (++p.messages > 40 || typeof text !== "string" ||
            text.length > (this.host ? 768 : 5200)) return this.remove(id,p);
        let data;
        try { data = JSON.parse(text); }
        catch { return this.remove(id,p); }
        if (!this.host && this.broker && !this.ready) {
          if (data?.type==="full") return this.fail(new Problem("full"));
          if (data?.type==="ready") {
            this.admitted = true;
            this.send(p,{type:"me",row:this.profile});
            return;
          }
          if (!this.admitted) return this.fail(new Problem("protocol"));
        }
        if (this.host && data?.type === "me") {
          const row = D.report(data.row);
          if (!row || (!p.row && this.members.length >= this.capacity)) return this.remove(id,p);
          p.received = now;
          if (JSON.stringify(p.row) !== JSON.stringify(row)) {
            p.row = row;
            this.broadcast();
          }
          return;
        }
        if (!this.host && data?.type === "board") {
          const view = D.board(data,this.auth.id);
          if (!view) return this.fail(new Problem("protocol"));
          p.received = now;
          this.ready = true;
          this.members = view.members;
          this.capacity = view.capacity;
          if (this.lastBoard !== text) {
            this.lastBoard = text;
            this.changed();
          }
          return;
        }
        if (!this.host && data?.type === "closed") return this.fail(new Problem("closed"));
        this.remove(id,p);
      };
    }
    send(peer,body) {
      const ch = peer?.channel;
      if (ch?.readyState !== "open" || ch.bufferedAmount > 65536) return;
      try {
        ch.send(JSON.stringify(body));
        peer.sent = performance.now();
      } catch { ch.close(); }
    }
    broadcast() {
      if (this.closed || !this.host || !this.ready) return;
      this.members = [{id:"host",...this.profile}];
      for (const [id,p] of this.peers) if (p.row) this.members.push({id,...p.row});
      for (const p of this.peers.values()) {
        if (p.row) this.send(p,{type:"board",capacity:this.capacity,members:this.members});
      }
      this.changed();
    }
    update(profile) {
      if (this.closed || JSON.stringify(this.profile) === JSON.stringify(profile)) return;
      this.profile = profile;
      if (this.host) this.broadcast();
      else if (!this.broker || this.admitted) this.send(this.peers.get("host"),{type:"me",row:profile});
    }
    pulse() {
      const now = performance.now();
      for (const [id,p] of this.peers) {
        if (now - p.received > 28000) {
          this.remove(id,p);
        } else if (now - p.sent > 6500 && (this.host ? p.row : this.ready)) {
          // Repeat the latest snapshot to repair a dropped/coalesced update.
          this.send(p,this.host ? {type:"board",capacity:this.capacity,members:this.members} :
            {type:"me",row:this.profile});
        }
      }
    }
    remove(id,p,drop=true) {
      if (this.closed || this.peers.get(id) !== p) return;
      if (!this.host) return this.fail(new Problem(this.ready ? "dropped" : this.broker ? "direct" : "timeout"));
      this.peers.delete(id);
      p.pc.close();
      if (drop && !this.broker) signal({...this.auth,op:"drop",peer:id}).catch(() => {});
      if (p.row) this.broadcast();
    }
    fail(problem) {
      if (this.closed) return;
      this.close();
      this.failed(problem);
    }
    close() {
      if (this.closed) return;
      this.closed = true;
      clearTimeout(this.timer);
      clearTimeout(this.waitAnswer);
      this.broker?.close();
      for (const end of this.refusals.values()) end();
      clearInterval(this.ticker);
      for (const p of this.peers.values()) {
        if (this.host) this.send(p,{type:"closed"});
        p.pc.close();
      }
      this.peers.clear();
      this.guest?.close();
      if (this.auth && !this.broker) signal({...this.auth,op:"leave"}).catch(() => {});
    }
  }

  return Object.freeze({Link,Problem});
})();
