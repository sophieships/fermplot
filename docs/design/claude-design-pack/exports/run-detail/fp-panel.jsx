/* fermPlot run detail — chart panel, chip bar, metric picker, hover card, states */
const {Badge,Button,Input,Checkbox,Th,Td}=window.FermPlotDesignSystem_1d2a06;
const CHART_H=150,X_H=18,GUT=34,PAD=12;
const slotColor=i=>`var(--chart-${(i%8)+1})`;
const plotWidth=w=>w-2-PAD*2-GUT;

function Chart({mk,slot,w,cursor}){
  const m=METRICS[mk],pw=plotWidth(w),[d0,d1]=m.dom;
  const X=t=>t/T_END*pw,Y=v=>CHART_H-(v-d0)/(d1-d0)*CHART_H;
  const pts=series(mk),ap=assayPoints(mk);
  const d=pts.map((p,i)=>(i?"L":"M")+X(p.t).toFixed(1)+" "+Math.max(0,Math.min(CHART_H,Y(p.v))).toFixed(1)).join(" ");
  const col=slotColor(slot),xt=[0,72,144,216,288];
  const cv=cursor!=null?+valueAt(mk,cursor):null;
  return <svg width={pw+GUT} height={CHART_H+X_H} style={{display:"block"}} role="img" aria-label={`${m.name} against elapsed hours`}>
    <g transform={`translate(${GUT},0)`}>
      {PHASES.filter(p=>p.name==="production").map(p=><rect key={p.name} x={X(p.from)} y={0} width={X(p.to)-X(p.from)} height={CHART_H} style={{fill:"color-mix(in srgb, var(--event) 4%, transparent)"}}></rect>)}
      {m.ticks.map(t=><line key={t} x1={0} x2={pw} y1={Y(t)} y2={Y(t)} style={{stroke:"var(--chart-grid)"}} strokeWidth="1"></line>)}
      {EVENTS.map(e=>{const x=Math.min(pw-.5,X(e.t)),right=x<pw-72;
        return <g key={e.label}>
          <line x1={x} x2={x} y1={0} y2={CHART_H} style={{stroke:"var(--event)"}} strokeWidth="1"></line>
          <text transform={`translate(${right?x+3:x-13},5) rotate(90)`} style={{fill:"var(--event)",fontFamily:"var(--font-sans)",fontSize:"12px"}}>{e.label}</text>
        </g>;})}
      <path d={d} fill="none" stroke={col} strokeWidth="1.5" strokeLinejoin="round"></path>
      {ap.map(p=>p.q==="suspect"
        ?<circle key={p.t} cx={X(p.t)} cy={Y(p.v)} r="3.2" fill="none" stroke={col} strokeWidth="1.4"></circle>
        :<circle key={p.t} cx={X(p.t)} cy={Y(p.v)} r="2.6" fill={col} stroke="var(--card)" strokeWidth="1"></circle>)}
      <line x1={0} x2={pw} y1={CHART_H} y2={CHART_H} style={{stroke:"var(--border)"}} strokeWidth="1"></line>
      {cursor!=null&&<g>
        <line x1={X(cursor)} x2={X(cursor)} y1={0} y2={CHART_H} style={{stroke:"var(--primary)"}} strokeWidth="1"></line>
        <circle cx={X(cursor)} cy={Y(cv)} r="3" fill="var(--primary)" stroke="var(--card)" strokeWidth="1.5"></circle>
      </g>}
      {xt.filter(t=>cursor==null||Math.abs(X(t)-X(cursor))>34).map(t=><text key={t} x={X(t)} y={CHART_H+13} textAnchor={t?"middle":"start"} style={{fill:"var(--chart-axis)",fontFamily:"var(--font-mono)",fontSize:"12px"}}>{t}</text>)}
      {cursor!=null&&<g>
        <rect x={X(cursor)-21} y={CHART_H+2} width="42" height="15" rx="3" style={{fill:"var(--primary)"}}></rect>
        <text x={X(cursor)} y={CHART_H+13} textAnchor="middle" style={{fill:"var(--primary-foreground)",fontFamily:"var(--font-mono)",fontSize:"12px"}}>{cursor.toFixed(0)} h</text>
      </g>}
    </g>
    {m.ticks.map(t=><text key={t} x={GUT-6} y={Math.max(9,Y(t)+4)} textAnchor="end" style={{fill:"var(--chart-axis)",fontFamily:"var(--font-mono)",fontSize:"12px"}}>{t}</text>)}
  </svg>;
}

function PanelMenu(){
  return <div className="fp-pop" style={{top:28,right:6,width:164,padding:"4px 0"}} role="menu" data-part="radix:DropdownMenu.Content">
    <button className="fp-mi" role="menuitem"><Icon name="photo" size={15} sw={1.75}/>Export PNG</button>
    <button className="fp-mi" role="menuitem"><Icon name="table" size={15} sw={1.75}/>View as table</button>
  </div>;
}

function Panel({mk,slot,w,cursor,hover,menuOpen,failed}){
  const m=METRICS[mk];
  return <section className="fp-panel" aria-label={m.name} data-part="shadcn:Card">
    <header className="fp-panel__hd">
      <span className="fp-swatch" style={{background:slotColor(slot)}}></span>
      <span className="fp-panel__ttl">{m.name}</span>
      {m.unit&&<span className="fp-panel__u">{m.unit}</span>}
      <span style={{flex:1}}></span>
      <button className="fp-iconbtn" aria-label={`${m.name} panel menu`}><Icon name="dots" size={16}/></button>
    </header>
    {failed
      ?<div style={{height:CHART_H+X_H,display:"flex",flexDirection:"column",alignItems:"center",justifyContent:"center",gap:6,border:"1px dashed var(--border)",borderRadius:"var(--radius-md)"}}>
        <span style={{color:"var(--error)"}}><Icon name="alert" size={20} sw={1.75}/></span>
        <div style={{fontSize:14,fontWeight:500}}>{m.name} did not load</div>
        <div className="fp-note">Request timed out after 30 s. Other panels are unaffected.</div>
        <Button variant="secondary" size="sm" style={{marginTop:2}}><Icon name="refresh" size={14} sw={1.75}/>Retry panel</Button>
      </div>
      :<div style={{marginTop:4}}><Chart mk={mk} slot={slot} w={w} cursor={cursor}/></div>}
    <div className="fp-panel__ft">
      {failed?<span>no data rendered · last good load 4 min ago</span>
        :m.assay?<span>showing <span className="fp-mono">{Math.floor(T_END/m.assay)+1}</span> assay points · offline, no downsampling</span>
        :<span>showing <span className="fp-mono">800</span> of <span className="fp-mono">5,214</span> points · extrema preserved</span>}
    </div>
    {menuOpen&&<PanelMenu/>}

    {hover&&<HoverCard w={w}/>}
  </section>;
}

function HoverCard({w,keys=PRESETS.Growth,t=186}){
  const pw=plotWidth(w),x=GUT+PAD+t/T_END*pw+12;
  return <div className="fp-hover" style={{left:x,top:40}} role="tooltip" data-part="shadcn:HoverCard.Content">
    <div className="fp-hover__hd">
      <span className="fp-mono" style={{fontSize:13,fontWeight:500}}>t = {t.toFixed(1)} h</span>
      <span className="fp-note fp-mono" style={{fontSize:12}}>{clockAt(t)}</span>
    </div>
    {keys.map((k,i)=>{const m=METRICS[k],q=QUALITY[k]||"good",qc={good:["✓","--quality-good"],suspect:["!","--quality-suspect"],bad:["✕","--quality-bad"]}[q];
      return <div className="fp-hover__r" key={k}>
        <span className="fp-swatch" style={{background:slotColor(i)}}></span>
        <span style={{whiteSpace:"nowrap",overflow:"hidden",textOverflow:"ellipsis"}}>{m.name}</span>
        <span className="fp-hover__v">{valueAt(k,t)}{m.unit&&<span style={{color:"var(--muted-foreground)",fontSize:12}}> {m.unit}</span>}</span>
        <span className="fp-q" style={{color:`var(${qc[1]})`}} title={q}>{qc[0]}</span>
      </div>;})}
    <div className="fp-note" style={{marginTop:5,paddingTop:5,borderTop:"1px solid var(--border)",fontSize:12}}>✓ good · ! suspect — viability point flagged by range rule</div>
  </div>;
}

function Chip({mk,slot}){
  const m=METRICS[mk];
  return <span className="fp-chip" data-part="shadcn:Badge (interactive)">
    <span className="fp-swatch" style={{background:slotColor(slot)}}></span>
    {m.name}{m.unit&&<span className="fp-chip__u">{m.unit}</span>}
    <button className="fp-x" aria-label={`Remove ${m.name}`}><Icon name="x" size={12} sw={2.2}/></button>
  </span>;
}

function Segmented({items,value,label}){
  return <div className="fp-seg" role="group" aria-label={label} data-part="radix:ToggleGroup">
    {items.map(it=><button key={it.v} className={it.v===value?"on":""} aria-pressed={it.v===value}>{it.icon&&<Icon name={it.icon} size={13} sw={1.9}/>}{it.label}</button>)}
  </div>;
}

function MetricPicker({selected=PRESETS.Growth,top=34,left=0}){
  return <div className="fp-pop" style={{top,left,width:344,padding:"8px 0 0"}} data-part="radix:Popover.Content + shadcn:Command">
    <div style={{padding:"0 10px 8px",borderBottom:"1px solid var(--border)"}}>
      <div style={{position:"relative"}}>
        <span style={{position:"absolute",left:8,top:8,color:"var(--muted-foreground)"}}><Icon name="search" size={15} sw={1.75}/></span>
        <Input placeholder="Search 23 metrics" style={{width:"100%",paddingLeft:29}}/>
      </div>
    </div>
    <div style={{maxHeight:296,overflow:"hidden"}}>
      {FAMILIES.map(f=><div key={f}>
        <div className="fp-pick__grp">{f}<span className="fp-mono" style={{marginLeft:5,fontWeight:400}}>{Object.keys(METRICS).filter(k=>METRICS[k].family===f).length}</span></div>
        {Object.keys(METRICS).filter(k=>METRICS[k].family===f).map(k=><label className="fp-pick__row" key={k}>
          <Checkbox defaultChecked={selected.includes(k)}/>
          <span>{METRICS[k].name}</span>
          <span className="fp-pick__u">{METRICS[k].unit||"—"}</span>
        </label>)}
      </div>)}
    </div>
    <div style={{display:"flex",alignItems:"center",gap:8,padding:"8px 10px",borderTop:"1px solid var(--border)",background:"var(--card)",borderRadius:"0 0 var(--radius-lg) var(--radius-lg)"}}>
      <span className="fp-note"><span className="fp-mono">4</span> of <span className="fp-mono">23</span> plotted · max <span className="fp-mono">12</span></span>
      <span style={{flex:1}}></span>
      <Button variant="ghost" size="sm">Cancel</Button>
      <Button size="sm">Plot selected</Button>
    </div>
  </div>;
}

function SkeletonPanel({w}){
  return <section className="fp-panel">
    <header className="fp-panel__hd"><span className="fp-skel" style={{width:12,height:3}}></span><span className="fp-skel" style={{width:118,height:11}}></span><span className="fp-skel" style={{width:44,height:9}}></span></header>
    <div style={{marginTop:4,display:"flex",gap:8,height:CHART_H+X_H}}>
      <div style={{display:"flex",flexDirection:"column",justifyContent:"space-between",width:24,paddingBottom:20}}>
        {[0,1,2,3].map(i=><span key={i} className="fp-skel" style={{width:20,height:9}}></span>)}
      </div>
      <div className="fp-skel" style={{flex:1,marginBottom:20,borderRadius:6,opacity:.62}}></div>
    </div>
    <div className="fp-panel__ft"><span className="fp-skel" style={{width:172,height:9}}></span></div>
  </section>;
}

function EmptyState({h=300}){
  return <div className="fp-empty" style={{height:h}}>
    <span style={{color:"var(--muted-foreground)"}}><Icon name="chart" size={26} sw={1.6}/></span>
    <div style={{fontSize:14,fontWeight:500}}>No measurements yet</div>
    <div className="fp-note" style={{maxWidth:420,fontSize:14}}>This run has 23 mapped metrics but no measurement rows — the reactor export has not been ingested.</div>
    <Button style={{marginTop:4}}><Icon name="upload" size={15} sw={1.75}/>Upload run data</Button>
  </div>;
}

function OverlayChart({w,keys=["vcd","viab"],cursor=186}){
  const pw=w-2-PAD*2-GUT*2,h=250;
  const a=METRICS[keys[0]],b=METRICS[keys[1]];
  const X=t=>t/T_END*pw;
  const mkPath=(k,dom)=>series(k).map((p,i)=>(i?"L":"M")+X(p.t).toFixed(1)+" "+(h-(p.v-dom[0])/(dom[1]-dom[0])*h).toFixed(1)).join(" ");
  return <section className="fp-panel" data-part="shadcn:Card">
    <header className="fp-panel__hd">
      <span className="fp-panel__ttl">Overlay — one axis group</span>
      <span style={{flex:1}}></span>
      <span className="fp-row" style={{gap:14}}>
        <span className="fp-row" style={{gap:6,fontSize:12}}><span className="fp-swatch" style={{background:slotColor(0)}}></span>{a.name}<span className="fp-panel__u">{a.unit}</span><span className="fp-note">left</span></span>
        <span className="fp-row" style={{gap:6,fontSize:12}}><span className="fp-swatch" style={{background:slotColor(1)}}></span>{b.name}<span className="fp-panel__u">{b.unit}</span><span className="fp-note">right</span></span>
      </span>
      <button className="fp-iconbtn" aria-label="Overlay menu"><Icon name="dots" size={16}/></button>
    </header>
    <svg width={pw+GUT*2} height={h+X_H} style={{display:"block",marginTop:4}}>
      <g transform={`translate(${GUT},0)`}>
        {PHASES.filter(p=>p.name==="production").map(p=><rect key={p.name} x={X(p.from)} y={0} width={X(p.to)-X(p.from)} height={h} style={{fill:"color-mix(in srgb, var(--event) 4%, transparent)"}}></rect>)}
        {a.ticks.map(t=><line key={t} x1={0} x2={pw} y1={h-(t-a.dom[0])/(a.dom[1]-a.dom[0])*h} y2={h-(t-a.dom[0])/(a.dom[1]-a.dom[0])*h} style={{stroke:"var(--chart-grid)"}}></line>)}
        {EVENTS.map(e=>{const x=Math.min(pw-.5,X(e.t)),right=x<pw-72;return <g key={e.label}>
          <line x1={x} x2={x} y1={0} y2={h} style={{stroke:"var(--event)"}} strokeWidth="1"></line>
          <text transform={`translate(${right?x+3:x-13},5) rotate(90)`} style={{fill:"var(--event)",fontFamily:"var(--font-sans)",fontSize:"12px"}}>{e.label}</text></g>;})}
        <path d={mkPath(keys[0],a.dom)} fill="none" stroke={slotColor(0)} strokeWidth="1.5"></path>
        <path d={mkPath(keys[1],b.dom)} fill="none" stroke={slotColor(1)} strokeWidth="1.5"></path>
        <line x1={0} x2={pw} y1={h} y2={h} style={{stroke:"var(--border)"}}></line>
        <line x1={X(cursor)} x2={X(cursor)} y1={0} y2={h} style={{stroke:"var(--primary)"}}></line>
        {[0,72,144,216,288].map(t=><text key={t} x={X(t)} y={h+13} textAnchor={t?"middle":"start"} style={{fill:"var(--chart-axis)",fontFamily:"var(--font-mono)",fontSize:"12px"}}>{t}</text>)}
      </g>
      {a.ticks.map(t=><text key={t} x={GUT-6} y={Math.max(9,h-(t-a.dom[0])/(a.dom[1]-a.dom[0])*h+4)} textAnchor="end" style={{fill:slotColor(0),fontFamily:"var(--font-mono)",fontSize:"12px"}}>{t}</text>)}
      {b.ticks.map(t=><text key={t} x={GUT+pw+6} y={Math.max(9,h-(t-b.dom[0])/(b.dom[1]-b.dom[0])*h+4)} style={{fill:slotColor(1),fontFamily:"var(--font-mono)",fontSize:"12px"}}>{t}</text>)}
    </svg>
    <div className="fp-panel__ft">Overlay plots one axis group — two y-axes maximum. Titer <span className="fp-mono">g/L</span> and IVCD <span className="fp-mono">10⁶ cell·day/mL</span> stay in Panels view.</div>
  </section>;
}

Object.assign(window,{Chart,Panel,PanelMenu,HoverCard,Chip,Segmented,MetricPicker,SkeletonPanel,EmptyState,OverlayChart,slotColor,plotWidth,CHART_H,X_H,GUT,PAD});
