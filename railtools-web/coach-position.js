(() => {
  "use strict";
  const cache = new Map();
  const esc = (v) => String(v ?? "").replace(/[&<>'"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","'":"&#39;",'"':"&quot;"}[c]));
  const API = (document.querySelector('meta[name="rail-coach-api"]')?.content || "").trim().replace(/\/+$/, "");
  const classes = {
    ac1:["ac1","1st AC"],ac2:["ac2","2nd AC"],ac3:["ac3","3rd AC"],chair:["chair","Chair Car"],
    sleeper:["sleeper","Sleeper"],general:["general","General"],pantry:["pantry","Pantry"],
    luggage:["luggage","Luggage / Generator"],guard:["general","Brake Van"]
  };
  function kind(code, label="") {
    const c=String(code||"").toUpperCase(), t=String(label||"").toLowerCase();
    if (/^(H|HA)/.test(c)||/1st|first ac/.test(t)) return "ac1";
    if (/^A/.test(c)||/2nd|second ac/.test(t)) return "ac2";
    if (/^B|^M/.test(c)||/3rd|third ac|economy/.test(t)) return "ac3";
    if (/^C|^E/.test(c)||/chair|executive/.test(t)) return "chair";
    if (/^S\d/.test(c)||/sleeper/.test(t)) return "sleeper";
    if (/^(GEN|GS|D)/.test(c)||/general/.test(t)) return "general";
    if (/^(PC|PANTRY)/.test(c)||/pantry/.test(t)) return "pantry";
    if (/LPR|EOG|SLR|GUARD|BRAKE/.test(c)||/luggage|generator|guard|brake/.test(t)) return "luggage";
    return "general";
  }
  function normalize(payload, number) {
    const list=Array.isArray(payload?.coaches)?payload.coaches:Array.isArray(payload?.sequence)?payload.sequence:[];
    const coaches=list.map((x,i)=>{
      const code=String(typeof x==="string"?x:(x.code||x.coach||x.name||"")).trim();
      const label=typeof x==="object"?(x.type||x.class||x.description||""):"";
      return {code,label:String(label||classes[kind(code)][1]),kind:kind(code,label),position:Number(x.position||x.sequence||i+1),detail:x.detail||""};
    }).filter(x=>x.code);
    if (!coaches.length) throw new Error("Coach sequence was not present in the source response.");
    return {train_number:String(payload.train_number||payload.trainNumber||number),train_name:payload.train_name||payload.trainName||"",coaches,source:payload.source||"TrainMate",verified:payload.verified??null,locomotive:payload.locomotive||payload.loco||null};
  }
  async function load(number) {
    const n=String(number||"").replace(/\D/g,"");
    if (!/^\d{5}$/.test(n)) throw new Error("Enter a valid 5-digit train number.");
    if(cache.has(n)) return cache.get(n);
    const req=(async()=>{
      const url=API?API+"/coach?train="+encodeURIComponent(n):"https://trainmate.in/train-coach/"+encodeURIComponent(n);
      const res=await fetch(url,{headers:{Accept:"application/json, text/html"}});
      if(!res.ok) throw new Error("Coach source returned HTTP "+res.status+".");
      const type=res.headers.get("content-type")||"";
      if(type.includes("json")) return normalize(await res.json(),n);
      const html=await res.text();
      const doc=new DOMParser().parseFromString(html,"text/html");
      const nodes=[...doc.querySelectorAll("[data-coach], [class*=coach-card], [class*=CoachCard], [class*=coach-tile]")];
      const found=nodes.map((el,i)=>{
        const code=el.getAttribute("data-coach")||el.querySelector("strong,h3,h4")?.textContent||el.textContent;
        const match=String(code).match(/\b(?:LPR|SLRD|EOG|GEN|GS|S\d{1,2}|B\d{1,2}|A\d{1,2}|H\d?|HA\d?|M\d|C\d|E\d|PC|GUARD)\b/i);
        return match?{code:match[0].toUpperCase(),type:el.textContent.trim()}:null;
      }).filter(Boolean);
      if(!found.length) throw new Error("TrainMate did not expose coach data to the browser. Configure the server-side coach proxy to scrape the page.");
      return normalize({train_number:n,coaches:found,source:"TrainMate"},n);
    })();
    cache.set(n,req);
    try{return await req;}catch(e){cache.delete(n);throw e;}
  }
  function render(host, data) {
    const old=host.querySelector(".coach-position-card"); if(old) old.remove();
    const card=document.createElement("section"); card.className="coach-position-card";
    card.innerHTML=`<div class="coach-position-head"><div><h2>Coach Position</h2><div class="coach-position-sub">${esc(data.train_number)} · ${esc(data.train_name||"Train rake sequence")} · ${data.coaches.length} coaches</div></div><div class="coach-position-tools"><input type="search" maxlength="8" placeholder="Find coach e.g. S3" aria-label="Find coach"><button type="button" data-direction="left">Engine on LEFT</button><button type="button" data-direction="right">Engine on RIGHT</button></div></div><div class="coach-position-frame"><div class="coach-position-direction"><span class="front">🟢 🚂 FRONT / ENGINE</span><span>REAR / GUARD 🚃 ⚪</span></div><div class="coach-position-track" tabindex="0" aria-label="Scrollable train coach sequence"><div class="coach-position-train"></div></div></div><div class="coach-position-legend">${Object.entries(classes).filter(([k])=>k!=="guard").map(([k,v])=>`<span><i style="--legend:${({ac1:"#3b82f6",ac2:"#10b981",ac3:"#6366f1",chair:"#a855f7",sleeper:"#f59e0b",general:"#94a3b8",pantry:"#ef4444",luggage:"#a8a29e"})[k]}"></i>${v[1]}</span>`).join("")}</div><div class="coach-position-detail" aria-live="polite"><strong>Select a coach</strong><span>Tap any coach to see its position and category.</span></div><div class="coach-position-note">Sequence is shown from engine to guard as supplied by the coach-data source. Confirm the rake and platform direction with railway display boards; coach arrangements can change.</div>`;
    const train=card.querySelector(".coach-position-train"), detail=card.querySelector(".coach-position-detail"), search=card.querySelector("input");
    let reversed=false,selected=null,found=null;
    function paint(){
      const list=reversed?[...data.coaches].reverse():data.coaches;
      train.innerHTML=list.map((c,i)=>`<button type="button" class="coach-unit ${/GUARD|SLRD/.test(c.code)?"guard":""} ${found===c.code?"is-found":""} ${selected===c.code?"is-selected":""}" data-kind="${esc(c.kind)}" data-code="${esc(c.code)}" aria-label="Coach ${esc(c.code)}, position ${c.position}"><span class="coach-windows"><i></i><i></i></span><span class="coach-index">#${c.position}</span><strong>${esc(c.code)}</strong><small>${esc(classes[c.kind]?.[1]||c.label)}</small></button>`).join("");
      card.querySelectorAll(".coach-unit").forEach(btn=>btn.addEventListener("click",()=>{
        const c=data.coaches.find(x=>x.code===btn.dataset.code); selected=c.code; paint();
        detail.innerHTML=`<strong>${esc(c.code)} · Position #${c.position}</strong><span>${esc(classes[c.kind]?.[1]||c.label)}${c.detail?" · "+esc(c.detail):""}</span>`;
      }));
    }
    card.querySelectorAll("[data-direction]").forEach(btn=>btn.addEventListener("click",()=>{
      reversed=btn.dataset.direction==="right"; card.querySelectorAll("[data-direction]").forEach(b=>b.classList.toggle("is-active",b===btn)); paint();
      card.querySelector(".coach-position-direction").innerHTML=reversed?'<span>REAR / GUARD 🚃 ⚪</span><span class="front">🟢 🚂 ENGINE / FRONT</span>':'<span class="front">🟢 🚂 FRONT / ENGINE</span><span>REAR / GUARD 🚃 ⚪</span>';
    }));
    search.addEventListener("input",()=>{
      const q=search.value.trim().toUpperCase(); found=q?data.coaches.find(c=>c.code.toUpperCase()===q)?.code:null; paint();
      if(found){const el=train.querySelector('[data-code="'+CSS.escape(found)+'"]');el?.scrollIntoView({behavior:"smooth",block:"nearest",inline:"center"});}
    });
    paint(); host.append(card);
  }
  function mount(host,data){
    const number=String(data.train_number||"").replace(/\D/g,"");
    if(!number||host.querySelector(".coach-position-card"))return;
    const shell=document.createElement("section");shell.className="coach-position-card";
    shell.innerHTML='<div class="coach-position-empty">Loading coach sequence…</div>';host.append(shell);
    load(number).then(result=>{shell.remove();render(host,result);}).catch(error=>{
      shell.innerHTML='<div class="coach-position-empty"><strong>Coach position unavailable</strong><br>'+esc(error.message)+'<br><br>Coach data has not been guessed or substituted.</div>';
    });
  }
  window.RailCoachPosition={load,mount};
})();