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
      const code=String(typeof x==="string"?x:(x?.code||x?.coach||x?.name||"")).trim();
      const label=typeof x==="object"&&x?(x.type||x.class||x.description||""):"";
      return {code,label:String(label||classes[kind(code)][1]),kind:kind(code,label),position:Number(x?.position||x?.sequence||i+1),detail:x?.detail||""};
    }).filter(x=>x.code);
    if (!coaches.length) throw new Error("Coach sequence was not present in the source response.");
    return {
      train_number:String(payload.train_number||payload.trainNumber||number),
      train_name:payload.train_name||payload.trainName||"",
      coaches,
      coach_count:Number(payload.coach_count||coaches.length),
      rake_type:payload.rake_type||"",
      classes:Array.isArray(payload.classes)?payload.classes:[],
      source:payload.source||"TrainMate",
      source_url:payload.source_url||"",
      verified:payload.verified??null,
      locomotive:payload.locomotive||payload.loco||null,
      fetched_at:payload.fetched_at||""
    };
  }
  async function load(number) {
    const n=String(number||"").replace(/\\D/g,"");
    if (!/^\\d{5}$/.test(n)) throw new Error("Enter a valid 5-digit train number.");
    if(cache.has(n)) return cache.get(n);
    if(!API) throw new Error("The live coach-data proxy is not configured yet. The TrainMate page is available, but browser access is blocked; configure the server-side API URL first.");
    const req=(async()=>{
      const url=API+"/coach?train="+encodeURIComponent(n);
      let res;
      try { res=await fetch(url,{headers:{Accept:"application/json"}}); }
      catch { throw new Error("Could not reach the coach-data service. Check its deployment and API URL."); }
      let payload=null;
      try { payload=await res.json(); } catch { /* keep the generic source error below */ }
      if(!res.ok||!payload) throw new Error(payload?.error||("Coach API returned HTTP "+res.status+"."));
      if(payload.success===false) throw new Error(payload.error||"TrainMate coach data is unavailable.");
      return normalize(payload,n);
    })();
    cache.set(n,req);
    try{return await req;}catch(e){cache.delete(n);throw e;}
  }
  function render(host, data) {
    const old=host.querySelector(".coach-position-card"); if(old) old.remove();
    const card=document.createElement("section"); card.className="coach-position-card";
    const classesText=(data.classes||[]).map(code=>'<span class="coach-position-class">'+esc(code)+'</span>').join("");
    const verified=data.verified?'<span class="coach-position-verified">✓ Verified '+esc(data.rake_type||"")+' Rake</span>':"";
    card.innerHTML=`<div class="coach-position-head">
      <div class="coach-position-title">
        <h2>Coach Position</h2>
        <div class="coach-position-sub">${esc(data.train_number)} · ${esc(data.train_name||"Train rake sequence")}</div>
        <div class="coach-position-meta"><span>${data.coaches.length} Coaches</span>${data.rake_type?'<span>'+esc(data.rake_type)+' Rake</span>':""}${verified}${classesText}</div>
      </div>
      <div class="coach-position-tools">
        <input type="search" maxlength="8" placeholder="Find coach e.g. S3" aria-label="Find coach">
        <button type="button" data-direction="left" class="is-active">Engine on LEFT</button>
        <button type="button" data-direction="right">Engine on RIGHT</button>
      </div>
    </div>
    <div class="coach-position-frame">
      <div class="coach-position-direction"><span class="front">🟢 🚂 FRONT / ENGINE</span><span>REAR / GUARD 🚃 ⚪</span></div>
      <div class="coach-position-track" tabindex="0" aria-label="Scrollable train coach sequence"><div class="coach-position-train"></div></div>
    </div>
    <div class="coach-position-legend">${Object.entries(classes).filter(([k])=>k!=="guard").map(([k,v])=>`<span><i style="--legend:${({ac1:"#3b82f6",ac2:"#10b981",ac3:"#6366f1",chair:"#a855f7",sleeper:"#f59e0b",general:"#94a3b8",pantry:"#ef4444",luggage:"#a8a29e"})[k]}"></i>${v[1]}</span>`).join("")}</div>
    <div class="coach-position-detail" aria-live="polite"><strong>Select a coach</strong><span>Tap any coach to see its position and category.</span></div>
    <div class="coach-position-note">Coach order and locomotive details are read from TrainMate. Actual rake placement can change; confirm the platform display before boarding.</div>`;
    const train=card.querySelector(".coach-position-train"), detail=card.querySelector(".coach-position-detail"), search=card.querySelector("input");
    let reversed=false,selected=null,found=null;
    function paint(){
      const list=reversed?[...data.coaches].reverse():data.coaches;
      const engine=data.locomotive?{
        code:String(data.locomotive.model||"LOCO"),
        number:String(data.locomotive.number||""),
        kind:"loco",
        label:"Locomotive"
      }:null;
      const units=reversed?(engine?[...list,engine]:list):(engine?[engine,...list]:list);
      train.innerHTML=units.map(c=>{
        if(c.kind==="loco") return `<div class="coach-unit loco" aria-label="Locomotive ${esc(c.code)} ${esc(c.number)}"><span class="coach-windows"><i></i><i></i></span><strong>${esc(c.code)}</strong><small>${esc(c.number||"Locomotive")}</small></div>`;
        return `<button type="button" class="coach-unit ${/GUARD|SLRD/.test(c.code)?"guard":""} ${found===c.code?"is-found":""} ${selected===c.code?"is-selected":""}" data-kind="${esc(c.kind)}" data-code="${esc(c.code)}" aria-label="Coach ${esc(c.code)}, position ${c.position}"><span class="coach-windows"><i></i><i></i></span><span class="coach-index">#${c.position}</span><strong>${esc(c.code)}</strong><small>${esc(classes[c.kind]?.[1]||c.label)}</small></button>`;
      }).join("");
      card.querySelectorAll(".coach-unit[data-code]").forEach(btn=>btn.addEventListener("click",()=>{
        const c=data.coaches.find(x=>x.code===btn.dataset.code); selected=c.code; paint();
        detail.innerHTML=`<strong>${esc(c.code)} · Position #${c.position}</strong><span>${esc(classes[c.kind]?.[1]||c.label)}${c.detail?" · "+esc(c.detail):""}</span>`;
      }));
    }
    card.querySelectorAll("[data-direction]").forEach(btn=>btn.addEventListener("click",()=>{
      reversed=btn.dataset.direction==="right";
      card.querySelectorAll("[data-direction]").forEach(b=>b.classList.toggle("is-active",b===btn));
      paint();
      card.querySelector(".coach-position-direction").innerHTML=reversed
        ?'<span>REAR / GUARD 🚃 ⚪</span><span class="front">🟢 🚂 ENGINE / FRONT</span>'
        :'<span class="front">🟢 🚂 FRONT / ENGINE</span><span>REAR / GUARD 🚃 ⚪</span>';
    }));
    search.addEventListener("input",()=>{
      const q=search.value.trim().toUpperCase();
      found=q?data.coaches.find(c=>c.code.toUpperCase()===q)?.code:null;
      paint();
      if(found){
        const el=train.querySelector('[data-code="'+CSS.escape(found)+'"]');
        el?.scrollIntoView({behavior:"smooth",block:"nearest",inline:"center"});
      }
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