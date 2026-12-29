"use strict";

// Only this projection of a local frame can travel over the room channel.
// Counts are snapshots, not increments: an OCR correction replaces one life.
const PartyData = (() => {
  const labels = Object.freeze({
    idle:"等待开局", ended:"对局结束", off:"未开启记录", mock:"模拟模式",
    waiting:"等待阵亡", reading:"识别中", read:"已记录", missed:"未读到",
    paused:"已暂停", unavailable:"识别不可用", lost:"等待对局数据"
  });
  const bounded = (n,max) => Number.isSafeInteger(n) && n >= 0 && n <= max;
  const memberID = id => typeof id === "string" && /^[a-f0-9]{16}$/.test(id);
  function nickname(input) {
    if (typeof input !== "string") return "";
    const text = input.normalize("NFKC").trim().replace(/ +/g," ");
    return /^[\p{L}\p{N}_ .·-]{1,12}$/u.test(text) ? text : "";
  }
  function factor(input) {
    const value = String(input).normalize("NFKC").trim();
    if (!/^(?:[0-9]{1,2}(?:\.[0-9]{0,2})?|\.[0-9]{1,2})$/.test(value)) return null;
    const [whole,decimal=""] = value.split(".");
    const hundredths = Number(whole)*100 + Number(decimal.padEnd(2,"0"));
    return hundredths >= 1 && hundredths <= 1000 ? hundredths : null;
  }
  const scale = (damage,rate) => damage == null ? null : Math.floor((damage*rate + 50)/100);
  function snapshot(frame, name, rate) {
    const d = frame?.damage;
    const idle = frame?.phase !== "IN_GAME";
    const profile = {name,rate,count:0,deaths:0,current:null,total:null};
    if (frame?.phase === "POST_GAME") return {...profile,status:"ended"};
    if (frame?.mock) return {...profile,status:"mock"};
    if (!frame?.vision?.death_recap) return {...profile,status:"off"};
    if (idle) return {...profile,status:"idle"};
    if (!frame.live || !d) return {...profile,status:"lost"};
    const count = d.records.length;
    const status = d.current != null ? "read" : d.status === "reading" ? "reading" :
      ["paused","unavailable","display","covered","hidden","missing","permission"].includes(d.status) ?
        (d.status === "paused" ? "paused" : "unavailable") : d.deaths ? "missed" : "waiting";
    // Round the whole cumulative amount once, independently of the latest life.
    return {...profile,status,count,deaths:d.deaths,current:scale(d.current,rate),
      total:count ? scale(d.total,rate) : null};
  }
  // Copy only allowed fields. Never trust an alias, role or a claimed sender ID.
  function report(value) {
    if (!value || typeof value !== "object") return null;
    const {name,rate,count,deaths,current,total,status} = value;
    if (!name || name !== nickname(name) || !bounded(rate,1000) || rate < 1 ||
        !bounded(deaths,999) || !bounded(count,deaths) || typeof status !== "string" ||
        !Object.hasOwn(labels,status) ||
        (count ? !bounded(total,count*10000000) : total !== null) ||
        (status === "read" ? !count || !bounded(current,Math.min(total,10000000)) : current !== null) ||
        (["idle","ended","lost","mock","off","waiting"].includes(status) && deaths !== 0)) return null;
    return {name,rate,count,deaths,current,total,status};
  }
  function board(message, ownID) {
    const {capacity,members} = message || {};
    if (!Number.isInteger(capacity) || capacity < 2 || capacity > 10 ||
        !Array.isArray(members) || !members.length || members.length > capacity) return null;
    const ids = new Set(), rows = [];
    for (const value of members) {
      const row = report(value);
      if (!row || (value.id !== "host" && !memberID(value.id)) || ids.has(value.id)) return null;
      ids.add(value.id);
      rows.push({id:value.id,...row});
    }
    return ids.has("host") && ids.has(ownID) ? {capacity,members:rows} : null;
  }
  function sorted(rows) {
    return [...rows].sort((a,b) => (b.total ?? -1) - (a.total ?? -1));
  }
  return Object.freeze({labels,nickname,factor,scale,snapshot,report,board,sorted,memberID});
})();
