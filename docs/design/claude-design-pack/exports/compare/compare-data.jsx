/* fermPlot Compare workspace — cohort data, metric model, icons.
   Values, geometry and typography are the accepted Run detail build (uploads/spec.md, uploads/fp-panel.jsx). */
const CHART_H=150,X_H=18,GUT=34,PAD=12,T_END=336;
const slotColor=i=>`var(--chart-${(i%8)+1})`;
const plotWidth=w=>w-2-PAD*2-GUT;

const RUNS=[
  {id:"s1000",name:"fp-mab-411_singapore_1000",exp:"FP-MAB-411",site:"Singapore MSAT",status:"completed",dur:312,seed:7,vmax:23.4,tmid:112,titer:5.4,viabK:1},
  {id:"s1001",name:"fp-mab-411_singapore_1001",exp:"FP-MAB-411",site:"Singapore MSAT",status:"completed",dur:312,seed:19,vmax:21.8,tmid:118,titer:4.9,viabK:1.1},
  {id:"s2000",name:"fp-mab-412_singapore_1000",exp:"FP-MAB-412",site:"Singapore MSAT",status:"completed",dur:288,seed:31,vmax:19.2,tmid:104,titer:4.2,viabK:1.25},
  {id:"u1000",name:"fp-mab-402_utrecht_1000",exp:"FP-MAB-402",site:"Utrecht PD",status:"completed",dur:336,seed:43,vmax:25.1,tmid:126,titer:6.1,viabK:.85},
  {id:"u1001",name:"fp-mab-402_utrecht_1001",exp:"FP-MAB-402",site:"Utrecht PD",status:"aborted",dur:216,seed:57,vmax:16.4,tmid:120,titer:2.6,viabK:1.45},
  {id:"u4150",name:"fp-mab-415_utrecht_1000",exp:"FP-MAB-415",site:"Utrecht PD",status:"completed",dur:312,seed:71,vmax:22.6,tmid:110,titer:5,viabK:.95}
];
const RUN_BY=Object.fromEntries(RUNS.map(r=>[r.id,r]));
const slotOf=id=>RUNS.findIndex(r=>r.id===id);
const runColor=id=>slotColor(slotOf(id));

/* Candidate runs for the Add runs sheet (cohort + library) */
const LIBRARY=[
  {name:"fp-mab-415_utrecht_1001",exp:"FP-MAB-415",site:"Utrecht PD",status:"running",started:"24 Aug 2026, 08:00 CEST"},
  {name:"fp-mab-411_singapore_1002",exp:"FP-MAB-411",site:"Singapore MSAT",status:"completed",started:"11 Aug 2026, 20:00 SGT"},
  {name:"fp-mab-402_utrecht_1002",exp:"FP-MAB-402",site:"Utrecht PD",status:"completed",started:"03 Aug 2026, 09:30 CEST"},
  {name:"fp-mab-418_singapore_1000",exp:"FP-MAB-418",site:"Singapore MSAT",status:"failed",started:"29 Jul 2026, 20:00 SGT"},
  {name:"fp-mab-412_singapore_1001",exp:"FP-MAB-412",site:"Singapore MSAT",status:"completed",started:"21 Jul 2026, 20:00 SGT"}
];

const METRICS={
  vcd:{name:"Viable cell density",unit:"10⁶ cells/mL",dom:[0,26],ticks:[0,8,16,24],family:"Growth",dp:1},
  viab:{name:"Viability",unit:"%",dom:[55,100],ticks:[60,80,100],family:"Growth",dp:1},
  titer:{name:"Titer",unit:"g/L",dom:[0,7],ticks:[0,2,4,6],family:"Growth",assay:24,dp:2},
  ivcd:{name:"IVCD",unit:"10⁶ cell·day/mL",dom:[0,170],ticks:[0,50,100,150],family:"Growth",dp:0}
};
const PRESET_GROWTH=["vcd","viab","titer","ivcd"];
/* Strict unit reconciliation: this run reports VCD in cells/mL, so it is excluded from that one panel. */
const EXCLUDED={vcd:["u4150"]};
const QUALITY={"u1001|viab":"suspect","s2000|titer":"suspect"};
/* Event times collapse to a cohort spread band — one label per event, not one rule per run. */
const SPREADS=[{label:"Feed start",from:36,to:44},{label:"Induction",from:66,to:78},{label:"Harvest",from:288,to:336}];

function lcg(seed){let s=seed*48271%2147483647;return()=>(s=s*48271%2147483647)/2147483647-.5}
const _cache={};
function series(mk,rid){
  const key=mk+"|"+rid;if(_cache[key])return _cache[key];
  const r=RUN_BY[rid],m=METRICS[mk],n=lcg(r.seed+mk.length*13),out=[],step=m.assay||4;
  const tpk=r.dur*.76;
  const vcdAt=t=>r.vmax/(1+Math.exp(-(t-r.tmid)/26))*(t>tpk?Math.exp(-(t-tpk)/280):1);
  let acc=0;
  for(let t=0;t<=r.dur;t+=step){
    let v;
    if(mk==="vcd")v=vcdAt(t)*(1+n()*.024);
    else if(mk==="viab")v=Math.max(56,98-r.viabK*38*Math.pow(t/r.dur,3.2))+n()*.5;
    else if(mk==="titer")v=r.titer/(1+Math.exp(-(t-.62*r.dur)/(.13*r.dur)))*(1+n()*.03);
    else{acc+=vcdAt(t)*step/24;v=acc*(1+n()*.01)}
    out.push({t,v:Math.max(0,v)});
  }
  return _cache[key]=out;
}
function valueAt(mk,rid,t){
  const s=series(mk,rid);if(t>RUN_BY[rid].dur)return null;
  let a=s[0];for(const p of s){if(p.t<=t)a=p;else{const f=(t-a.t)/(p.t-a.t);return a.v+(p.v-a.v)*f}}
  return a.v;
}
const fmt=(mk,v)=>v==null?null:v.toFixed(METRICS[mk].dp);
const agg=(mk,rid,how)=>{
  if((EXCLUDED[mk]||[]).includes(rid))return null;
  const s=series(mk,rid);return how==="max"?Math.max(...s.map(p=>p.v)):s[s.length-1].v;
};
const durText=h=>`${Math.floor(h/24)} d ${h%24} h`;
function clockAt(t){
  const d=new Date(Date.UTC(2026,7,12,12,0)+t*36e5);
  const mo=["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"][d.getUTCMonth()];
  return `${String(d.getUTCDate()).padStart(2,"0")} ${mo} ${d.getUTCFullYear()}, ${String(d.getUTCHours()).padStart(2,"0")}:${String(d.getUTCMinutes()).padStart(2,"0")} SGT`;
}

/* Tabler icons, inline SVG, 24 grid */
const P={
  sidebar:["M4 4h16v16H4z","M9 4v16"],search:["M10 3a7 7 0 1 0 0 14a7 7 0 0 0 0 -14","M21 21l-6 -6"],sun:["M12 8a4 4 0 1 0 0 8a4 4 0 0 0 0 -8","M12 3v2","M12 19v2","M3 12h2","M19 12h2","M5.6 5.6l1.4 1.4","M17 17l1.4 1.4","M18.4 5.6l-1.4 1.4","M7 17l-1.4 1.4"],
  dashboard:["M4 4h7v7h-7z","M13 4h7v4h-7z","M13 10h7v10h-7z","M4 13h7v7h-7z"],runs:["M9 6h11","M9 12h11","M9 18h11","M5 6v.01","M5 12v.01","M5 18v.01"],
  analytics:["M4 19h16","M6 16v-5","M11 16v-9","M16 16v-3"],compare:["M3 8h18","M16 5l3 3l-3 3","M21 16H3","M8 13l-3 3l3 3"],
  upload:["M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2 -2v-2","M7 9l5 -5l5 5","M12 4v12"],
  library:["M12 6c4.97 0 9 -1.343 9 -3s-4.03 -3 -9 -3s-9 1.343 -9 3s4.03 3 9 3","M3 6v6c0 1.657 4.03 3 9 3s9 -1.343 9 -3v-6","M3 12v6c0 1.657 4.03 3 9 3s9 -1.343 9 -3v-6"],
  metrics:["M5 9h14","M5 15h14","M11 4l-2 16","M15 4l-2 16"],settings:["M12 15a3 3 0 1 0 0 -6a3 3 0 0 0 0 6","M10.3 3.6a1.9 1.9 0 0 0 3.4 0a1.9 1.9 0 0 1 2.8 1.2a1.9 1.9 0 0 0 2.4 2.4a1.9 1.9 0 0 1 1.2 2.8a1.9 1.9 0 0 0 0 3.4a1.9 1.9 0 0 1 -1.2 2.8a1.9 1.9 0 0 0 -2.4 2.4a1.9 1.9 0 0 1 -2.8 1.2a1.9 1.9 0 0 0 -3.4 0a1.9 1.9 0 0 1 -2.8 -1.2a1.9 1.9 0 0 0 -2.4 -2.4a1.9 1.9 0 0 1 -1.2 -2.8a1.9 1.9 0 0 0 0 -3.4a1.9 1.9 0 0 1 1.2 -2.8a1.9 1.9 0 0 0 2.4 -2.4a1.9 1.9 0 0 1 2.8 -1.2"],
  help:["M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0 -18","M12 17v.01","M12 13.5a1.5 1.5 0 0 1 1 -1.5a2.6 2.6 0 1 0 -3 -4"],
  x:["M18 6l-12 12","M6 6l12 12"],plus:["M12 5v14","M5 12h14"],chevron:["M6 9l6 6l6 -6"],right:["M9 6l6 6l-6 6"],
  download:["M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2 -2v-2","M7 11l5 5l5 -5","M12 4v12"],
  table:["M4 4h16v16H4z","M4 10h16","M10 4v16"],photo:["M15 8h.01","M4 4h16v16H4z","M4 16l4 -4a2 2 0 0 1 3 0l5 5"],
  refresh:["M20 11a8.1 8.1 0 0 0 -15.5 -2m-.5 -4v4h4","M4 13a8.1 8.1 0 0 0 15.5 2m.5 4v-4h-4"],
  alert:["M12 9v4","M12 17v.01","M10.2 4l-8.4 14a2 2 0 0 0 1.7 3h16.9a2 2 0 0 0 1.7 -3l-8.4 -14a2 2 0 0 0 -3.5 0"],
  grid:["M4 4h7v7h-7z","M13 4h7v7h-7z","M4 13h7v7h-7z","M13 13h7v7h-7z"],overlay:["M4 19h16","M4 15l4 -6l4 2l4 -5l4 4","M4 19l5 -3l4 2l4 -4l3 2"],
  chart:["M4 19h16","M4 15l4 -6l4 2l4 -5l4 4"],clock:["M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0 -18","M12 7v5l3 3"],
  info:["M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0 -18","M12 8v.01","M11 12h1v4h1"],filter:["M4 4h16v2.2a2 2 0 0 1 -.6 1.4l-4.4 4.4v7l-6 -3v-4l-4.4 -4.4a2 2 0 0 1 -.6 -1.4z"],
  dots:["M12 6v.01","M12 12v.01","M12 18v.01"],history:["M12 8v4l3 2","M3.05 11a9 9 0 1 1 .5 4","M3 4v5h5"],menu:["M4 6h16","M4 12h16","M4 18h16"],
  trash:["M4 7h16","M10 11v6","M14 11v6","M5 7l1 12a2 2 0 0 0 2 2h8a2 2 0 0 0 2 -2l1 -12","M9 7v-3h6v3"]
};
function Icon({name,size=16,sw=2}){
  const d=P[name]||[];
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={sw} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={{flex:"none",display:"block"}}>{d.map((p,i)=><path key={i} d={p}></path>)}</svg>;
}
Object.assign(window,{CHART_H,X_H,GUT,PAD,T_END,slotColor,plotWidth,RUNS,RUN_BY,slotOf,runColor,LIBRARY,METRICS,PRESET_GROWTH,EXCLUDED,QUALITY,SPREADS,series,valueAt,fmt,agg,durText,clockAt,Icon});
