"use strict";
const statusEl = document.querySelector("#status"), canvas = document.querySelector("#trace");
const ctx = canvas.getContext("2d"), totalEl = document.querySelector("#total");
const grid = document.querySelector("#ports"), sampleTime = document.querySelector("#sampleTime");
const ids = ["c1","c2","c3","a"], cards = new Map();
for (const key of ids) {
  const card = document.createElement("article"); card.className = "port";
  const title = document.createElement("h2"); title.textContent = key === "a" ? "USB-A" : key.toUpperCase();
  const nodes = ["reading","detail","protocol"].map(label=>{const p=document.createElement("p"); p.className=label; return p;});
  card.append(title,...nodes); grid.append(card); cards.set(key,nodes);
}
const fmt = n => Number.isFinite(n) ? n.toFixed(1) : "—";
function show(s) {
  const fresh = s?.status === "ready" && Date.now()/1000 - s.updated_at < 8;
  const mock = s?.source === "mock";
  statusEl.classList.toggle("mock", mock);
  statusEl.textContent = (mock ? "模拟数据 · " : "") + (fresh ? "正在更新" : s?.status === "connecting" ? "连接中" : "无实时数据");
  totalEl.firstChild.nodeValue = (fresh ? fmt(s.total_w) : "—") + " ";
  for (const key of ids) {
    const [w,v,p] = cards.get(key), r = fresh ? s.ports[key] : null;
    w.textContent = r?.combined_into ? "合并" : (fmt(r?.power_w) + " W");
    v.textContent = r?.combined_into ? "读数见 C3" : (fmt(r?.voltage_v) + " V · " + fmt(r?.current_a) + " A");
    p.textContent = r?.combined_with ? "C3 + USB-A 共享" : r?.protocol ?? (r?.active === false ? "无输出" : "—");
  }
  ctx.clearRect(0,0,canvas.width,canvas.height);
  const history = fresh && Array.isArray(s.history) ? s.history : [];
  if (history.length > 1) {
    const t0 = history.at(-1).t - 120, max = Math.max(15, ...history.map(point=>point.w));
    ctx.beginPath(); ctx.lineWidth=3; ctx.strokeStyle="#93ecc4";
    history.filter(point=>point.t>=t0).forEach((v,i)=>{
      const x=8+(canvas.width-16)*(v.t-t0)/120, y=canvas.height-8-(canvas.height-16)*v.w/max;
      if(i===0) ctx.moveTo(x,y); else ctx.lineTo(x,y);
    });
    ctx.stroke();
  }
  sampleTime.textContent = fresh ? new Date(s.updated_at*1000).toLocaleTimeString("zh-CN") + " · 最近两分钟" : "等待读数";
}
let timer, running=false;
async function poll() {
  if (document.hidden || running) return;
  running=true;
  try {
    const response = await fetch("/api/status", {cache:"no-store", signal:AbortSignal.timeout(1800)});
    if (!response.ok) throw new Error("status");
    show(await response.json());
  } catch { show(null); }
  finally {running=false; if(!document.hidden) timer=setTimeout(poll,1200);}
}
document.addEventListener("visibilitychange", ()=>{
  clearTimeout(timer);
  if(!document.hidden) poll();
});
show(null); poll();
