/* Compare workspace — chart frame, panels, cohort strip, controls, summary table, sheets, states.
   Geometry and type are verbatim from the accepted Run detail spec; colour means RUN here, never metric. */
const {Badge,Button,Input,Checkbox,Th,Td,Sheet,Segmented,EmptyState,Skeleton,SkeletonPanel}=window.FermPlotDesignSystem_1d2a06;

function Bands({X,h}){
  return <g>{SPREADS.map(s=>{const x0=X(s.from),x1=X(s.to),lab=x0<X(T_END)-84;
    return <g key={s.label}>
      <rect x={x0} y={0} width={Math.max(2,x1-x0)} height={h} style={{fill:"color-mix(in srgb, var(--event) 6%, transparent)"}}></rect>
      <line x1={x0} x2={x0} y1={0} y2={h} style={{stroke:"var(--event)"}} strokeWidth="1"></line>
      <text transform={`translate(${lab?x0+3:x0-13},5) rotate(90)`} style={{fill:"var(--event)",fontFamily:"var(--font-sans)",fontSize:"12px"}}>{s.label}</text>
    </g>;})}</g>;
}

function CChart({mk,w,runIds,cursor,h=CHART_H}){
  const m=METRICS[mk],pw=plotWidth(w),[d0,d1]=m.dom;
  const X=t=>t/T_END*pw,Y=v=>Math.max(0,Math.min(h,h-(v-d0)/(d1-d0)*h));
  const ids=runIds.filter(id=>!(EXCLUDED[mk]||[]).includes(id));
  const xt=[0,72,144,216,288];
  return <svg width={pw+GUT} height={h+X_H} style={{display:"block"}} role="img" aria-label={`${m.name} for ${ids.length} runs against elapsed hours from inoculation`}>
    <g transform={`translate(${GUT},0)`}>
      <Bands X={X} h={h}/>
      {m.ticks.map(t=><line key={t} x1={0} x2={pw} y1={Y(t)} y2={Y(t)} style={{stroke:"var(--chart-grid)"}} strokeWidth="1"></line>)}
      {ids.map(id=>{const pts=series(mk,id),col=runColor(id);
        const d=pts.map((p,i)=>(i?"L":"M")+X(p.t).toFixed(1)+" "+Y(p.v).toFixed(1)).join(" ");
        return <g key={id}>
          <path d={d} fill="none" stroke={col} strokeWidth="1.5" strokeLinejoin="round"></path>
          {m.assay&&pts.map(p=>{const q=QUALITY[id+"|"+mk]==="suspect"&&p.t===192;
            return q?<circle key={p.t} cx={X(p.t)} cy={Y(p.v)} r="3.2" fill="none" stroke={col} strokeWidth="1.4"></circle>
              :<circle key={p.t} cx={X(p.t)} cy={Y(p.v)} r="2.6" fill={col} stroke="var(--card)" strokeWidth="1"></circle>;})}
        </g>;})}
      <line x1={0} x2={pw} y1={h} y2={h} style={{stroke:"var(--border)"}} strokeWidth="1"></line>
      {cursor!=null&&<g>
        <line x1={X(cursor)} x2={X(cursor)} y1={0} y2={h} style={{stroke:"var(--primary)"}} strokeWidth="1"></line>
        {ids.map(id=>{const v=valueAt(mk,id,cursor);return v==null?null:<circle key={id} cx={X(cursor)} cy={Y(v)} r="3" fill={runColor(id)} stroke="var(--card)" strokeWidth="1.5"></circle>;})}
      </g>}
      {xt.filter(t=>cursor==null||Math.abs(X(t)-X(cursor))>34).map(t=><text key={t} x={X(t)} y={h+13} textAnchor={t?"middle":"start"} style={{fill:"var(--chart-axis)",fontFamily:"var(--font-mono)",fontSize:"12px"}}>{t}</text>)}
      {cursor!=null&&<g>
        <rect x={X(cursor)-21} y={h+2} width="42" height="15" rx="3" style={{fill:"var(--primary)"}}></rect>
        <text x={X(cursor)} y={h+13} textAnchor="middle" style={{fill:"var(--primary-foreground)",fontFamily:"var(--font-mono)",fontSize:"12px"}}>{cursor.toFixed(0)} h</text>
      </g>}
    </g>
    {m.ticks.map(t=><text key={t} x={GUT-6} y={Math.max(9,Y(t)+4)} textAnchor="end" style={{fill:"var(--chart-axis)",fontFamily:"var(--font-mono)",fontSize:"12px"}}>{t}</text>)}
  </svg>;
}

function PanelMenu(){
  return <div className="fp-pop" style={{top:28,right:6,width:172,padding:"4px 0"}} role="menu" data-part="radix:DropdownMenu.Content">
    <button className="fp-mi" role="menuitem"><Icon name="photo" size={15} sw={1.75}/>Export PNG</button>
    <button className="fp-mi" role="menuitem"><Icon name="download" size={15} sw={1.75}/>Export CSV, 6 runs</button>
    <button className="fp-mi" role="menuitem"><Icon name="table" size={15} sw={1.75}/>View as table</button>
  </div>;
}

function CPanel({mk,w,runIds,cursor,hover,menuOpen}){
  const m=METRICS[mk],ex=(EXCLUDED[mk]||[]).filter(id=>runIds.includes(id));
  const n=runIds.length-ex.length;
  return <section className="fp-panel" aria-label={`${m.name}, ${n} runs`} data-part="shadcn:Card">
    <header className="fp-panel__hd">
      <span className="fp-panel__ttl">{m.name}</span>
      {m.unit&&<span className="fp-panel__u">{m.unit}</span>}
      <span className="fp-note">· <span className="fp-mono">{n}</span> runs</span>
      <span style={{flex:1}}></span>
      <button className="fp-iconbtn" aria-label={`${m.name} panel menu`}><Icon name="dots" size={16}/></button>
    </header>
    <div style={{marginTop:4}}><CChart mk={mk} w={w} runIds={runIds} cursor={cursor}/></div>
    <div className="fp-panel__ft">
      {m.assay
        ?<span>showing <span className="fp-mono">{Math.floor(T_END/m.assay)}</span> assay points per run · offline, no downsampling</span>
        :<span>showing <span className="fp-mono">800</span> of <span className="fp-mono">5,214</span> points per run · extrema preserved</span>}
      {ex.length>0&&<span>· <span className="fp-mono">{ex.length}</span> run excluded: {RUN_BY[ex[0]].name} reports cells/mL</span>}
    </div>
    {menuOpen&&<PanelMenu/>}
    {hover&&<CHoverCard w={w} mk={mk} runIds={runIds} t={hover}/>}
  </section>;
}

function CHoverCard({w,mk,runIds,t=186}){
  const m=METRICS[mk],pw=plotWidth(w),x=Math.min(GUT+PAD+t/T_END*pw+12,w-304-8);
  return <div className="fp-hover" style={{left:x,top:44}} role="tooltip" data-part="echarts tooltip → DS HoverCard">
    <div className="fp-hover__hd">
      <span className="fp-mono" style={{fontSize:13,fontWeight:500}}>t = {t.toFixed(1)} h</span>
      <span className="fp-note fp-mono" style={{fontSize:12}}>{clockAt(t)}</span>
    </div>
    <div className="fp-note" style={{padding:"4px 0 2px",fontWeight:500,color:"var(--foreground)",fontSize:12}}>{m.name}{m.unit?<span className="fp-mono" style={{color:"var(--muted-foreground)",fontWeight:400}}> {m.unit}</span>:null}</div>
    {runIds.map(id=>{
      const excluded=(EXCLUDED[mk]||[]).includes(id),v=excluded?null:valueAt(mk,id,t);
      const q=QUALITY[id+"|"+mk]||"good",qc={good:["✓","--quality-good"],suspect:["!","--quality-suspect"],bad:["✕","--quality-bad"]}[q];
      return <div className="fp-hover__r" key={id}>
        <span className="fp-swatch" style={{background:runColor(id)}}></span>
        <span style={{whiteSpace:"nowrap",overflow:"hidden",textOverflow:"ellipsis"}}>{RUN_BY[id].name}</span>
        <span className="fp-hover__v">{v==null?<span className="fp-note">no value</span>:fmt(mk,v)}</span>
        <span className="fp-q" style={{color:v==null?"var(--muted-foreground)":`var(${qc[1]})`}} title={q}>{v==null?"–":qc[0]}</span>
      </div>;})}
    <div className="fp-note" style={{marginTop:5,paddingTop:5,borderTop:"1px solid var(--border)",fontSize:12}}>
      {mk==="vcd"?"✓ good — fp-mab-415_utrecht_1000 excluded here: cells/mL under strict units":"✓ good · ! suspect — flagged by range rule"}
    </div>
  </div>;
}

function OverlayPanel({w,runIds,cursor,menu}){
  const a=METRICS.vcd,b=METRICS.titer,h=250,pw=w-2-PAD*2-GUT*2;
  const X=t=>t/T_END*pw;
  const path=(mk,dom,id)=>series(mk,id).map((p,i)=>(i?"L":"M")+X(p.t).toFixed(1)+" "+(h-(p.v-dom[0])/(dom[1]-dom[0])*h).toFixed(1)).join(" ");
  return <section className="fp-panel" data-part="shadcn:Card + ECharts (one axis group)">
    <header className="fp-panel__hd">
      <span className="fp-panel__ttl">Overlay</span>
      <span className="fp-note">· <span className="fp-mono">{runIds.length}</span> runs · <span className="fp-mono">2</span> metrics</span>
      <span style={{flex:1}}></span>
      <span className="fp-row" style={{gap:14,fontSize:12}}>
        <span className="fp-row" style={{gap:6}}><svg width="14" height="4" aria-hidden="true"><line x1="0" y1="2" x2="14" y2="2" stroke="var(--muted-foreground)" strokeWidth="1.5"></line></svg>{a.name}<span className="fp-panel__u">{a.unit}</span><span className="fp-note">left</span></span>
        <span className="fp-row" style={{gap:6}}><svg width="14" height="4" aria-hidden="true"><line x1="0" y1="2" x2="14" y2="2" stroke="var(--muted-foreground)" strokeWidth="1.5" strokeDasharray="3 2.5"></line></svg>{b.name}<span className="fp-panel__u">{b.unit}</span><span className="fp-note">right</span></span>
      </span>
      <button className="fp-iconbtn" aria-label="Overlay menu"><Icon name="dots" size={16}/></button>
    </header>
    <svg width={pw+GUT*2} height={h+X_H} style={{display:"block",marginTop:4}} role="img" aria-label="Viable cell density and titer for 6 runs, one axis group">
      <g transform={`translate(${GUT},0)`}>
        <Bands X={X} h={h}/>
        {a.ticks.map(t=><line key={t} x1={0} x2={pw} y1={h-(t-a.dom[0])/(a.dom[1]-a.dom[0])*h} y2={h-(t-a.dom[0])/(a.dom[1]-a.dom[0])*h} style={{stroke:"var(--chart-grid)"}} strokeWidth="1"></line>)}
        {runIds.filter(id=>!EXCLUDED.vcd.includes(id)).map(id=><path key={id} d={path("vcd",a.dom,id)} fill="none" stroke={runColor(id)} strokeWidth="1.5" strokeLinejoin="round"></path>)}
        {runIds.map(id=><path key={id+"t"} d={path("titer",b.dom,id)} fill="none" stroke={runColor(id)} strokeWidth="1.5" strokeDasharray="3 2.5"></path>)}
        <line x1={0} x2={pw} y1={h} y2={h} style={{stroke:"var(--border)"}} strokeWidth="1"></line>
        {cursor!=null&&<line x1={X(cursor)} x2={X(cursor)} y1={0} y2={h} style={{stroke:"var(--primary)"}} strokeWidth="1"></line>}
        {[0,72,144,216,288].map(t=><text key={t} x={X(t)} y={h+13} textAnchor={t?"middle":"start"} style={{fill:"var(--chart-axis)",fontFamily:"var(--font-mono)",fontSize:"12px"}}>{t}</text>)}
        {cursor!=null&&<g><rect x={X(cursor)-21} y={h+2} width="42" height="15" rx="3" style={{fill:"var(--primary)"}}></rect>
          <text x={X(cursor)} y={h+13} textAnchor="middle" style={{fill:"var(--primary-foreground)",fontFamily:"var(--font-mono)",fontSize:"12px"}}>{cursor.toFixed(0)} h</text></g>}
      </g>
      {a.ticks.map(t=><text key={t} x={GUT-6} y={Math.max(9,h-(t-a.dom[0])/(a.dom[1]-a.dom[0])*h+4)} textAnchor="end" style={{fill:"var(--chart-axis)",fontFamily:"var(--font-mono)",fontSize:"12px"}}>{t}</text>)}
      {b.ticks.map(t=><text key={t} x={GUT+pw+6} y={Math.max(9,h-(t-b.dom[0])/(b.dom[1]-b.dom[0])*h+4)} style={{fill:"var(--chart-axis)",fontFamily:"var(--font-mono)",fontSize:"12px"}}>{t}</text>)}
    </svg>
    {menu&&<PanelMenu/>}
    <div className="fp-panel__ft">Overlay plots one axis group — two y-axes maximum. Viability <span className="fp-mono">%</span> and IVCD <span className="fp-mono">10⁶ cell·day/mL</span> stay in Grid view. Line style separates the metric; colour stays the run.</div>
  </section>;
}

function RunChip({id,failed}){
  const r=RUN_BY[id];
  return <span className={"fp-runchip"+(failed?" fp-runchip--failed":"")} data-part="shadcn:Badge (interactive)" title={`${r.exp} · ${r.site}`}>
    <span className="fp-swatch" style={{background:failed?"var(--muted-foreground)":runColor(id)}}></span>
    <span className="fp-runchip__nm">{r.name}</span>
    {failed&&<span style={{color:"var(--error)",display:"inline-flex"}}><Icon name="alert" size={13} sw={2}/></span>}
    <button className="fp-x" aria-label={`Remove ${r.name} from cohort`}><Icon name="x" size={12} sw={2.2}/></button>
  </span>;
}

function CohortStrip({runIds,failedId,cap=12}){
  return <div className="fp-cohort" data-part="ToggleGroup of Badges — the cohort strip is also the legend">
    {runIds.map(id=><RunChip key={id} id={id} failed={id===failedId}/>)}
    <button className="fp-addbtn" data-part="radix:Sheet.Trigger"><Icon name="plus" size={13} sw={2}/>Add runs</button>
    <span className="fp-cap"><span className="fp-mono">{runIds.length}</span> of <span className="fp-mono">{cap}</span> runs · colour is the run</span>
  </div>;
}

function MetricChip({mk}){
  const m=METRICS[mk];
  return <span className="fp-chip" data-part="shadcn:Badge (interactive)">
    {m.name}{m.unit&&<span className="fp-chip__u">{m.unit}</span>}
    <button className="fp-x" aria-label={`Remove ${m.name}`}><Icon name="x" size={12} sw={2.2}/></button>
  </span>;
}

function ChipBar({keys=PRESET_GROWTH}){
  return <div className="fp-chips" data-part="DS ChipBar">
    {keys.map(k=><MetricChip key={k} mk={k}/>)}
    <button className="fp-addbtn" data-part="radix:Popover + shadcn:Command"><Icon name="plus" size={13} sw={2}/>Add metric</button>
  </div>;
}

function ControlRow({layout="grid",align="Align to inoculation",units="strict",compact}){
  return <div className="fp-ctrls" style={compact?{flexWrap:"wrap",gap:8}:null}>
    <Segmented label="Preset" value="growth" items={[{value:"growth",label:"Growth"},{value:"metab",label:"Metabolites"},{value:"process",label:"Process"},{value:"gases",label:"Gases"},{value:"custom",label:"Custom"}]}/>
    <button className="fp-select" data-part="radix:Select.Trigger"><Icon name="clock" size={14} sw={1.9}/>{align}<Icon name="chevron" size={13} sw={2}/></button>
    <span className="fp-ctrl">
      <span className="fp-ctrl__lb">Units</span>
      <Segmented label="Unit reconciliation" value={units} items={[{value:"strict",label:"Strict"},{value:"warn",label:"Warn"}]}/>
      <button className="fp-info" aria-label="What unit reconciliation does"><Icon name="info" size={15} sw={1.8}/></button>
    </span>
    {!compact&&<span style={{flex:1}}></span>}
    <Segmented label="Layout" value={layout} items={[{value:"grid",label:"Grid",icon:<Icon name="grid" size={13} sw={1.9}/>},{value:"overlay",label:"Overlay",icon:<Icon name="overlay" size={13} sw={1.9}/>}]}/>
  </div>;
}

function UnitsTip(){
  return <div className="fp-hover" style={{width:300,left:566,top:0}} role="tooltip" data-part="DS Tooltip">
    <div style={{fontSize:12,fontWeight:500,marginBottom:3}}>Unit reconciliation</div>
    <div className="fp-note" style={{fontSize:12,textWrap:"pretty"}}><b style={{color:"var(--foreground)",fontWeight:500}}>Strict</b> plots only runs whose stored unit matches the panel; excluded runs are named in that panel’s footnote. <b style={{color:"var(--foreground)",fontWeight:500}}>Warn</b> converts where a conversion exists and marks the converted series. Stored values never change.</div>
  </div>;
}

function SummaryTable({runIds,failedId,w}){
  return <div className="fp-card" style={{width:w}}>
    <div className="fp-card__hd">
      <span className="fp-card__ttl">Cohort summary</span>
      <span className="fp-note">· <span className="fp-mono">{runIds.length}</span> runs · aggregations computed over each run’s own window</span>
      <span style={{flex:1}}></span>
      <button className="fp-addcol" data-part="radix:Popover + shadcn:Command"><Icon name="plus" size={12} sw={2}/>Add column</button>
    </div>
    <div className="fp-tblwrap">
      <table className="fp-tbl" data-part="TanStack Table on a semantic <table>">
        <thead><tr>
          <Th className="stick">Run</Th>
          <Th>Experiment</Th>
          <Th>Site</Th>
          <Th numeric>Duration</Th>
          <Th numeric>Titer<span className="fp-th__unit">g/L</span><span className="fp-agg">· last</span></Th>
          <Th numeric>VCD<span className="fp-th__unit">10⁶ cells/mL</span><span className="fp-agg">· max</span></Th>
          <Th numeric>Viability<span className="fp-th__unit">%</span><span className="fp-agg">· min</span></Th>
        </tr></thead>
        <tbody>{runIds.map(id=>{const r=RUN_BY[id],dead=id===failedId;
          const t=dead?null:agg("titer",id,"last"),v=dead?null:agg("vcd",id,"max"),vb=dead?null:Math.min(...series("viab",id).map(p=>p.v));
          return <tr key={id}>
            <Td className="stick" strong><span className="fp-runcell"><span className="fp-swatch" style={{background:dead?"var(--muted-foreground)":runColor(id)}}></span>{r.name}{r.status!=="completed"&&<Badge variant={r.status}/>}</span></Td>
            <Td muted>{r.exp}</Td>
            <Td muted>{r.site}</Td>
            <Td numeric mono>{durText(r.dur)}</Td>
            <Td numeric mono>{t==null?<span className="fp-note">{dead?"not loaded":"—"}</span>:t.toFixed(2)}</Td>
            <Td numeric mono>{v==null?<span className="fp-note">{dead?"not loaded":"cells/mL"}</span>:v.toFixed(1)}</Td>
            <Td numeric mono>{vb==null?<span className="fp-note">not loaded</span>:vb.toFixed(1)}</Td>
          </tr>;})}</tbody>
      </table>
    </div>
  </div>;
}

function AddRunsSheet({inline,atCap,onClose=()=>{}}){
  const selected=atCap?12:6;
  return <Sheet open title="Add runs to the cohort" width={400} inline={inline} onClose={onClose}
    footer={<><span className="fp-cap" style={{marginRight:"auto"}}><span className="fp-mono">{selected}</span> of <span className="fp-mono">12</span> selected</span><Button variant="ghost" size="sm">Cancel</Button><Button size="sm">{atCap?"Swap 1 run":"Add 2 runs"}</Button></>}>
    <div style={{display:"flex",flexDirection:"column",gap:10}}>
      <div style={{position:"relative"}}>
        <span style={{position:"absolute",left:8,top:8,color:"var(--muted-foreground)"}}><Icon name="search" size={15} sw={1.75}/></span>
        <Input placeholder="Search 1,000 runs by name, experiment or lot" style={{width:"100%",paddingLeft:29}}/>
      </div>
      <div className="fp-fchips" data-part="radix:DropdownMenu triggers — same filters as the Runs list">
        <button className="fp-fchip on">Status<span className="fp-mono">completed</span><Icon name="chevron" size={12} sw={2}/></button>
        <button className="fp-fchip">Experiment<Icon name="chevron" size={12} sw={2}/></button>
        <button className="fp-fchip on">Site<span className="fp-mono">2</span><Icon name="chevron" size={12} sw={2}/></button>
        <button className="fp-fchip">Started<Icon name="chevron" size={12} sw={2}/></button>
      </div>
      {atCap&&<div className="fp-capline"><span style={{marginTop:1}}><Icon name="info" size={14} sw={1.9}/></span><span><span className="fp-mono">12</span> of <span className="fp-mono">12</span> — remove a run to add another. Picking one below asks which run to drop; nothing is dropped silently.</span></div>}
      <div>
        <div className="fp-pick__grp" style={{padding:"0 0 3px"}}>Results<span className="fp-mono" style={{marginLeft:5,fontWeight:400}}>{LIBRARY.length}</span></div>
        {LIBRARY.map((r,i)=><div className="fp-rrow" key={r.name}>
          {atCap
            ?<Button variant="ghost" size="sm" style={{order:2,flex:"none"}}>Swap in</Button>
            :<Checkbox defaultChecked={i<2}/>}
          <span data-txt style={{minWidth:0,flex:1,display:"flex",flexDirection:"column",gap:1,overflow:"hidden"}}>
            <span className="fp-rrow__nm">{r.name}</span>
            <span className="fp-rrow__mt">{r.exp} · {r.site} · started {r.started}</span>
          </span>
          {!atCap&&<span style={{flex:"none"}}><Badge variant={r.status}/></span>}
        </div>)}
      </div>
      {!atCap&&<div className="fp-cap" style={{textWrap:"pretty"}}>A cohort holds up to <span className="fp-mono">12</span> runs — <span className="fp-mono">6</span> slots left. Each added run takes the next colour slot.</div>}
    </div>
  </Sheet>;
}

function CohortSheet({runIds,onClose=()=>{}}){
  return <Sheet open title="Cohort" width={343} onClose={onClose}
    footer={<><span className="fp-cap" style={{marginRight:"auto"}}><span className="fp-mono">6</span> of <span className="fp-mono">12</span></span><Button size="sm"><Icon name="plus" size={13} sw={2}/>Add runs</Button></>}>
    <div style={{display:"flex",flexDirection:"column"}}>
      {runIds.map(id=>{const r=RUN_BY[id];
        return <div className="fp-rrow" key={id}>
          <span className="fp-swatch" style={{background:runColor(id)}}></span>
          <span data-txt style={{minWidth:0,flex:1,display:"flex",flexDirection:"column",gap:1,overflow:"hidden"}}>
            <span className="fp-rrow__nm">{r.name}</span>
            <span className="fp-rrow__mt">{r.site} · <span className="fp-mono">{durText(r.dur)}</span></span>
          </span>
          <button className="fp-x" style={{flex:"none"}} aria-label={`Remove ${r.name}`}><Icon name="x" size={13} sw={2.2}/></button>
        </div>;})}
    </div>
  </Sheet>;
}

function Banner({children,action}){
  return <div className="fp-banner" data-part="DS banner — a condition spanning panels">
    <Icon name="alert" size={16} sw={1.9}/><span style={{textWrap:"pretty"}}>{children}</span>
    <span style={{flex:1}}></span>{action}
  </div>;
}

function RecentCohorts(){
  const rows=[["Campaign review · 411 vs 402",6,"opened 2 days ago"],["Singapore MSAT 2 L, Q3",4,"opened 6 days ago"],["Induction timing screen",9,"opened 3 weeks ago"]];
  return <div className="fp-card">
    <div className="fp-card__hd"><span className="fp-card__ttl">Recent cohorts</span><span className="fp-note">· reopening one restores its runs, metrics and alignment</span></div>
    <div className="fp-recent">{rows.map(([n,c,w],i)=><div className="fp-recent__r" key={n} style={i?null:{borderTop:"none"}}>
      <span className="fp-swatches">{Array.from({length:Math.min(c,6)}).map((_,j)=><span key={j} className="fp-swatch" style={{background:slotColor(j),width:8,height:8,borderRadius:2}}></span>)}</span>
      {n}<span className="fp-note"><span className="fp-mono">{c}</span> runs</span><span className="fp-cap">{w}</span><Icon name="right" size={15} sw={1.9}/>
    </div>)}</div>
  </div>;
}

Object.assign(window,{CChart,CPanel,CHoverCard,OverlayPanel,PanelMenu,RunChip,CohortStrip,MetricChip,ChipBar,ControlRow,UnitsTip,SummaryTable,AddRunsSheet,CohortSheet,Banner,RecentCohorts,Badge,Button,Input,Checkbox,Th,Td,Sheet,Segmented,EmptyState,Skeleton,SkeletonPanel});
