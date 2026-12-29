"use strict";

// Minimal data-only PeerServer signaling. No remote scripts, media, TURN or
// scoreboard frames on this socket. Guests close it after the SDP exchange.
const PartyDirect = (() => {
  const endpoint = "wss://0.peerjs.com/peerjs?key=peerjs";
  const roomID = code => "amp2-room-" + code;
  const guestID = id => "amp2-member-" + id;
  const guestPattern = /^amp2-member-([0-9a-f]{16})$/;
  const randomHex = size => Array.from(crypto.getRandomValues(new Uint8Array(size)),
    b => b.toString(16).padStart(2,"0")).join("");
  function invite() {
    const draw = new Uint32Array(1);
    do { crypto.getRandomValues(draw); } while (draw[0] >= 4294000000);
    return String(draw[0] % 1000000).padStart(6,"0");
  }
  function valid(sdp) {
    if (typeof sdp !== "string" || sdp.length>8192 || !sdp.startsWith("v=0\r\n") ||
        /[^\t\r\n -~]/.test(sdp) || /\btyp relay\b/i.test(sdp)) return false;
    const media = sdp.split(/\r?\n/).filter(line=>line.startsWith("m="));
    return media.length===1 && /^m=application \d{1,5} UDP\/DTLS\/SCTP webrtc-datachannel$/.test(media[0]) &&
      sdp.includes("\na=fingerprint:sha-256 ") && sdp.includes("\na=ice-ufrag:") &&
      sdp.includes("\na=ice-pwd:") && (sdp.match(/\na=candidate:/g)||[]).length<=48;
  }

  class Broker {
    constructor(host, callbacks) {
      this.host = host;
      this.callbacks = callbacks;
      this.token = randomHex(20);
      this.closed = false;
      this.retry = 0;
    }
    async reserve(code) {
      this.id = this.host ? "host" : randomHex(8);
      if (!this.host && !/^[0-9]{6}$/.test(code)) throw new PartyLink.Problem("code");
      for (let attempt=0;attempt<5;attempt++) {
        this.code = this.host ? invite() : code;
        this.name = this.host ? roomID(this.code) : guestID(this.id);
        try {
          await this.open();
          return {id:this.id,code:this.code};
        } catch (e) {
          if (this.closed || e.code!=="taken") throw e;
          if (!this.host) this.id = randomHex(8);
        }
      }
      throw new PartyLink.Problem("busy");
    }
    open() {
      return new Promise((resolve,reject) => {
        if (this.closed) return reject(new PartyLink.Problem("closed"));
        const url = endpoint + "&id=" + this.name + "&token=" + this.token + "&version=1.5.5";
        let ws;
        try { ws = this.socket = new WebSocket(url); }
        catch { return reject(new PartyLink.Problem("broker")); }
        let confirmed = false;
        const stop = code => {
          if (this.socket !== ws) return;
          clearTimeout(deadline);
          clearInterval(this.heartbeat);
          this.socket = null;
          ws.close();
          if (!confirmed) reject(new PartyLink.Problem(code));
          else if (!this.closed && this.host) this.recover();
          else if (!this.closed) this.callbacks.fail("broker");
        };
        const deadline = setTimeout(()=>stop("broker"),9000);
        ws.onclose = ws.onerror = () => stop("broker");
        ws.onmessage = event => {
          if (this.closed || this.socket !== ws || typeof event.data !== "string" ||
              event.data.length > 13000) return;
          let msg;
          try { msg = JSON.parse(event.data); } catch { return; }
          if (!msg || typeof msg.type !== "string") return;
          if (msg.type === "ID-TAKEN") return stop("taken");
          if (msg.type === "ERROR" || msg.type === "INVALID-KEY") return stop("broker");
          if (!confirmed) {
            if (msg.type !== "OPEN") return;
            clearTimeout(deadline);
            confirmed = true;
            this.retry = 0;
            this.heartbeat = setInterval(() => {
              if (ws.readyState === WebSocket.OPEN) ws.send('{"type":"HEARTBEAT"}');
            },5000);
            resolve();
            return;
          }
          this.receive(msg);
        };
      });
    }
    recover() {
      if (this.closed) return;
      this.callbacks.status("暂停接收新成员，已有直连不受影响。正在恢复配对…");
      this.retryTimer = setTimeout(async () => {
        try {
          await this.open();
          if (!this.closed) this.callbacks.status("");
        } catch (e) {
          if (this.closed) return;
          if (e.code === "taken") {
            this.callbacks.status("原组队码已失效，已有直连不受影响。邀请新成员请重新建房。");
          } else this.recover();
        }
      },Math.min(30000,2000 * 2**Math.min(4,this.retry++)));
    }
    // Only allow a single data-channel offer/answer per pair. Never forward a
    // decoded WebSocket object to the link or expose a general-purpose send API.
    sendDescription(type,id,sdp) {
      if (!PartyData.memberID(id) || type!==(this.host?"ANSWER":"OFFER") ||
          !valid(sdp)) throw new PartyLink.Problem("sdp");
      if (this.socket?.readyState !== WebSocket.OPEN) throw new PartyLink.Problem("broker");
      const payload = {type:"data",connectionId:"dc_"+id};
      if (type === "OFFER") Object.assign(payload,{
        label:"pilot.damage.v1",reliable:true,serialization:"none"
      });
      payload.sdp = {type:type.toLowerCase(),sdp};
      const dst = this.host ? guestID(id) : roomID(this.code);
      this.socket.send(JSON.stringify({type,dst,payload}));
    }
    receive({type,src,payload}) {
      if (this.closed) return;
      if (this.host) {
        if (type!=="OFFER" || typeof src!=="string") return;
        const id = guestPattern.exec(src)?.[1];
        if (!id || payload?.connectionId!=="dc_"+id || payload.type!=="data" ||
            payload.sdp?.type!=="offer" || !valid(payload.sdp.sdp)) return;
        this.callbacks.offer(id,payload.sdp.sdp);
        return;
      }
      if (type==="EXPIRE" && (!src || src===roomID(this.code))) return this.callbacks.fail("expired");
      if (src !== roomID(this.code)) return;
      if (type==="LEAVE") return this.callbacks.fail("expired");
      if (type!=="ANSWER" || payload?.connectionId!=="dc_"+this.id || payload.type!=="data" ||
          payload.sdp?.type!=="answer" || !valid(payload.sdp.sdp)) return;
      this.close();
      this.callbacks.answer(payload.sdp.sdp);
    }
    close() {
      this.closed = true;
      clearInterval(this.heartbeat);
      clearTimeout(this.retryTimer);
      this.socket?.close();
    }
  }

  return Object.freeze({Broker});
})();
