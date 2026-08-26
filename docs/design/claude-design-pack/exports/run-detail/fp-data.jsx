/* fermPlot run detail — data model, metric registry, chart geometry, Tabler icon paths */
const L=(t,m,k)=>1/(1+Math.exp(-(t-m)/k));
const noiseAt=(t,seed)=>{const x=Math.sin((t*12.9898+seed*78.233))*43758.5453;return (x-Math.floor(x))-0.5;};
const T_END=312;

const METRICS={
  vcd:{name:"Viable cell density",unit:"10⁶ cells/mL",family:"Growth",dp:1,dom:[0,26],ticks:[0,8,16,24],n:0.35,f:t=>0.45+23*L(t,120,40)-Math.max(0,t-210)*0.045},
  tcd:{name:"Total cell density",unit:"10⁶ cells/mL",family:"Growth",dp:1,dom:[0,30],ticks:[0,10,20,30],n:0.4,f:t=>0.5+26.5*L(t,116,42)},
  viab:{name:"Viability",unit:"%",family:"Growth",dp:1,dom:[60,100],ticks:[60,80,100],n:0.45,f:t=>98.4-Math.max(0,t-140)*0.062-Math.max(0,t-250)*0.055},
  ivcd:{name:"IVCD",unit:"10⁶ cell·day/mL",family:"Growth",dp:0,dom:[0,150],ticks:[0,50,100,150],n:0.4,f:t=>146*L(t,176,58)-8},
  titer:{name:"Titer",unit:"g/L",family:"Product",dp:2,dom:[0,7],ticks:[0,2,4,6],n:0.03,assay:24,f:t=>6.55*L(t,196,49)-0.06},
  pconc:{name:"Product concentration",unit:"g/L",family:"Product",dp:2,dom:[0,7],ticks:[0,2,4,6],n:0.03,assay:24,f:t=>6.3*L(t,198,50)},
  csp:{name:"Cell specific productivity",unit:"pg/cell/day",family:"Product",dp:1,dom:[0,30],ticks:[0,10,20,30],n:0.5,assay:48,f:t=>14+9*L(t,150,50)},
  gluc:{name:"Glucose",unit:"g/L",family:"Metabolites",dp:2,dom:[0,9],ticks:[0,3,6,9],n:0.06,f:t=>{let v=7.4-t*0.009;[48,96,144,192,240,288].forEach(tf=>{if(t>=tf)v+=2.1*Math.exp(-(t-tf)/34)});return Math.max(0.4,v-3.2*L(t,150,70))}},
  lact:{name:"Lactate",unit:"g/L",family:"Metabolites",dp:2,dom:[0,3.5],ticks:[0,1,2,3],n:0.04,f:t=>2.75*L(t,88,28)-Math.max(0,t-180)*0.0058},
  gln:{name:"Glutamine",unit:"mM",family:"Metabolites",dp:2,dom:[0,5],ticks:[0,2,4],n:0.05,f:t=>0.28+4.1*Math.exp(-t/115)},
  nh4:{name:"Ammonia",unit:"mM",family:"Metabolites",dp:2,dom:[0,8],ticks:[0,2,4,6,8],n:0.06,f:t=>0.9+6.2*L(t,168,62)},
  osmo:{name:"Osmolality",unit:"mOsm/kg",family:"Metabolites",dp:0,dom:[280,440],ticks:[280,340,400],n:1.4,assay:24,f:t=>298+t*0.36},
  ph:{name:"pH",unit:"",family:"Process",dp:2,dom:[6.6,7.2],ticks:[6.7,6.9,7.1],n:0.012,f:t=>7.06-0.2*L(t,112,42)+(t>136&&t<150?0.08:0)},
  do:{name:"Dissolved oxygen",unit:"%",family:"Process",dp:1,dom:[0,110],ticks:[0,40,80],n:2.6,f:t=>t<14?100-4.4*t:41+7*Math.sin(t/3.1)},
  temp:{name:"Temperature",unit:"°C",family:"Process",dp:2,dom:[30,40],ticks:[32,35,38],n:0.06,f:t=>t<70?37:(t<80?37-(t-70)*0.42:32.8)},
  agit:{name:"Agitation",unit:"rpm",family:"Process",dp:0,dom:[0,200],ticks:[0,80,160],n:1.6,f:t=>t<72?95:135},
  vwt:{name:"Vessel weight",unit:"kg",family:"Process",dp:2,dom:[0,3],ticks:[0,1,2,3],n:0.01,f:t=>1.72+0.0035*t},
  base:{name:"Base added",unit:"kg",family:"Process",dp:3,dom:[0,0.4],ticks:[0,0.2,0.4],n:0.002,f:t=>0.33*L(t,150,70)},
  our:{name:"OUR",unit:"mmol/L/h",family:"Gases",dp:1,dom:[0,40],ticks:[0,10,20,30],n:0.6,f:t=>1+33*Math.exp(-Math.pow((t-172)/98,2))},
  cer:{name:"CER",unit:"mmol/L/h",family:"Gases",dp:1,dom:[0,40],ticks:[0,10,20,30],n:0.6,f:t=>0.9+31*Math.exp(-Math.pow((t-176)/100,2))},
  rq:{name:"RQ",unit:"",family:"Gases",dp:2,dom:[0.6,1.2],ticks:[0.7,0.9,1.1],n:0.02,f:t=>0.93+0.06*L(t,150,60)},
  airf:{name:"Air flow",unit:"L/min",family:"Gases",dp:2,dom:[0,1],ticks:[0,0.5,1],n:0.01,f:t=>0.32+0.28*L(t,140,60)},
  o2f:{name:"O₂ flow",unit:"L/min",family:"Gases",dp:3,dom:[0,0.3],ticks:[0,0.1,0.2,0.3],n:0.004,f:t=>0.02+0.19*Math.exp(-Math.pow((t-180)/110,2))},
};
const FAMILIES=["Growth","Product","Metabolites","Process","Gases"];
const PRESETS={Growth:["vcd","viab","titer","ivcd"],Metabolites:["gluc","lact","gln","nh4","osmo"],Process:["ph","do","temp","agit","vwt"],Gases:["our","cer","rq","airf"],Custom:[]};
const EVENTS=[{t:0,label:"Inoculation"},{t:48,label:"Feed start"},{t:72,label:"Induction"},{t:312,label:"Harvest"}];
const PHASES=[{from:0,to:72,name:"batch"},{from:72,to:312,name:"production"}];
const QUALITY={vcd:"good",viab:"suspect",titer:"good",ivcd:"good"};

function series(key){
  const m=METRICS[key],out=[],seed=key.length*7+key.charCodeAt(0);
  for(let t=0;t<=T_END;t+=2){out.push({t,v:m.f(t)+m.n*noiseAt(t,seed)*2});}
  return out;
}
function assayPoints(key){
  const m=METRICS[key];if(!m.assay)return[];const out=[],seed=key.charCodeAt(1)*3;
  for(let t=0;t<=T_END;t+=m.assay){out.push({t,v:m.f(t)+m.n*noiseAt(t,seed)*3,q:t===240?"suspect":"good"});}
  return out;
}
function valueAt(key,t){const m=METRICS[key];const seed=key.length*7+key.charCodeAt(0);return (m.f(t)+m.n*noiseAt(t,seed)*2).toFixed(m.dp);}
const clockAt=t=>{const d=new Date(Date.UTC(2025,1,19,12,0,0)+t*3600000);const mo=["Jan","Feb","Mar"][d.getUTCMonth()];return `${d.getUTCDate()} ${mo} 2025, ${String(d.getUTCHours()+8>23?d.getUTCHours()-16:d.getUTCHours()+8).padStart(2,"0")}:00 SGT`;};

const IP={
  dashboard:["M4 4h6v8h-6z","M14 4h6v5h-6z","M14 13h6v7h-6z","M4 16h6v4h-6z"],
  runs:["M3 17a2 2 0 1 0 4 0a2 2 0 0 0 -4 0","M17 7a2 2 0 1 0 4 0a2 2 0 0 0 -4 0","M11 19h5.5a3.5 3.5 0 0 0 0 -7h-8a3.5 3.5 0 0 1 0 -7h4.5"],
  analytics:["M3 3v18h18","M8 17v-5","M13 17v-9","M18 17v-3"],
  key:["M15 9m-1 0a1 1 0 1 0 2 0a1 1 0 1 0 -2 0","M14.5 4a5.5 5.5 0 0 1 5.5 5.5c0 3 -2.5 5.5 -5.5 5.5c-.9 0 -1.8 -.2 -2.5 -.6l-1.5 1.6h-2v2h-2v2h-3v-3l6.1 -6.1a5.5 5.5 0 0 1 4.9 -7z"],
  upload:["M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2 -2v-2","M7 9l5 -5l5 5","M12 4l0 12"],
  library:["M12 6m-8 0a8 3 0 1 0 16 0a8 3 0 1 0 -16 0","M4 6v6a8 3 0 0 0 16 0v-6","M4 12v6a8 3 0 0 0 16 0v-6"],
  metrics:["M4 20h16","M4 20v-4l10 -10l4 4l-10 10","M14 6l4 4"],
  settings:["M10.325 4.317c.426 -1.756 2.924 -1.756 3.35 0a1.724 1.724 0 0 0 2.573 1.066c1.543 -.94 3.31 .826 2.37 2.37a1.724 1.724 0 0 0 1.065 2.572c1.756 .426 1.756 2.924 0 3.35a1.724 1.724 0 0 0 -1.066 2.573c.94 1.543 -.826 3.31 -2.37 2.37a1.724 1.724 0 0 0 -2.572 1.065c-.426 1.756 -2.924 1.756 -3.35 0a1.724 1.724 0 0 0 -2.573 -1.066c-1.543 .94 -3.31 -.826 -2.37 -2.37a1.724 1.724 0 0 0 -1.065 -2.572c-1.756 -.426 -1.756 -2.924 0 -3.35a1.724 1.724 0 0 0 1.066 -2.573c-.94 -1.543 .826 -3.31 2.37 -2.37c1 .608 2.296 .07 2.572 -1.065z","M12 12m-3 0a3 3 0 1 0 6 0a3 3 0 1 0 -6 0"],
  help:["M12 12m-9 0a9 9 0 1 0 18 0a9 9 0 1 0 -18 0","M12 17l0 .01","M12 13.5a1.5 1.5 0 0 1 1 -1.5a2.6 2.6 0 1 0 -3 -4"],
  search:["M10 10m-7 0a7 7 0 1 0 14 0a7 7 0 1 0 -14 0","M21 21l-6 -6"],
  sun:["M12 12m-4 0a4 4 0 1 0 8 0a4 4 0 1 0 -8 0","M3 12h1M20 12h1M12 3v1M12 20v1M5.6 5.6l.7 .7M17.7 17.7l.7 .7M5.6 18.4l.7 -.7M17.7 6.3l.7 -.7"],
  moon:["M12 3c.132 0 .263 0 .393 0a7.5 7.5 0 0 0 7.92 12.446a9 9 0 1 1 -8.313 -12.454z"],
  sidebar:["M4 4m0 2a2 2 0 0 1 2 -2h12a2 2 0 0 1 2 2v12a2 2 0 0 1 -2 2h-12a2 2 0 0 1 -2 -2z","M9 4v16"],
  chevronR:["M9 6l6 6l-6 6"],
  chevronD:["M6 9l6 6l6 -6"],
  plus:["M12 5l0 14","M5 12l14 0"],
  x:["M18 6l-12 12","M6 6l12 12"],
  download:["M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2 -2v-2","M7 11l5 5l5 -5","M12 4l0 12"],
  compare:["M3 7h13","M13 4l3 3l-3 3","M21 17h-13","M11 14l-3 3l3 3"],
  table:["M4 5a2 2 0 0 1 2 -2h12a2 2 0 0 1 2 2v14a2 2 0 0 1 -2 2h-12a2 2 0 0 1 -2 -2z","M4 10h16","M10 3v18"],
  photo:["M15 8h.01","M3 6a3 3 0 0 1 3 -3h12a3 3 0 0 1 3 3v12a3 3 0 0 1 -3 3h-12a3 3 0 0 1 -3 -3z","M3 16l5 -5c.928 -.893 2.072 -.893 3 0l5 5","M14 14l1 -1c.928 -.893 2.072 -.893 3 0l3 3"],
  refresh:["M20 11a8.1 8.1 0 0 0 -15.5 -2m-.5 -4v4h4","M4 13a8.1 8.1 0 0 0 15.5 2m.5 4v-4h-4"],
  chart:["M4 19l16 0","M4 15l4 -6l4 2l4 -5l4 4"],
  panels:["M4 4h7v7h-7z","M13 4h7v7h-7z","M4 13h7v7h-7z","M13 13h7v7h-7z"],
  overlay:["M3 19l6 -8l4 4l3 -5l5 9z"],
  alert:["M12 9v4","M12 17l.01 0","M10.363 3.591l-8.106 13.534a1.914 1.914 0 0 0 1.636 2.871h16.214a1.914 1.914 0 0 0 1.636 -2.871l-8.106 -13.534a1.914 1.914 0 0 0 -3.274 0z"],
  menu:["M4 6h16","M4 12h16","M4 18h16"],
  pencil:["M4 20h4l10.5 -10.5a2.828 2.828 0 1 0 -4 -4l-10.5 10.5v4","M13.5 6.5l4 4"],
  archive:["M3 4m0 2a2 2 0 0 1 2 -2h14a2 2 0 0 1 2 2v1a2 2 0 0 1 -2 2h-14a2 2 0 0 1 -2 -2z","M5 9v8a2 2 0 0 0 2 2h10a2 2 0 0 0 2 -2v-8","M10 13h4"],
  dots:["M12 6m-1 0a1 1 0 1 0 2 0a1 1 0 1 0 -2 0","M12 12m-1 0a1 1 0 1 0 2 0a1 1 0 1 0 -2 0","M12 18m-1 0a1 1 0 1 0 2 0a1 1 0 1 0 -2 0"],
};
function Icon({name,size=16,sw=2,style}){
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={sw} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={{flex:"none",...style}}>
    {(IP[name]||[]).map((d,i)=><path key={i} d={d}></path>)}
  </svg>;
}
Object.assign(window,{METRICS,FAMILIES,PRESETS,EVENTS,PHASES,QUALITY,T_END,series,assayPoints,valueAt,clockAt,Icon,IP});
