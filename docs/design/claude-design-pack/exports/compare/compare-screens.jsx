/* Compare workspace — app chrome, screen compositions, canvas frames */
const {Badge,Button,Input,Segmented,EmptyState,Skeleton,SkeletonPanel,Sheet}=window.FermPlotDesignSystem_1d2a06;

function Side({w=240,dark}){
  return <nav className="fp-side" style={{width:w}} aria-label="Main" data-part="shadcn:Sidebar">
    <div className="fp-side__brand"><img src={dark?"assets/logo-dark.svg":"assets/logo.svg"} alt="" width="18" height="18" style={{display:"block"}}/><span className="fp-side__wm">fermPlot</span></div>
    <div style={{paddingTop:8}}>
      <div className="fp-nav">
        <a href="#"><Icon name="dashboard" size={16} sw={1.75}/>Dashboard</a>
        <a href="#"><Icon name="runs" size={16} sw={1.75}/>Runs</a>
        <a href="#" data-part="radix:Collapsible.Trigger"><Icon name="analytics" size={16} sw={1.75}/>Analytics<span style={{marginLeft:"auto",color:"var(--muted-foreground)",display:"flex"}}><Icon name="chevron" size={14} sw={1.9}/></span></a>
        <a href="#" className="sub">Overview</a>
        <a href="#" className="sub on">Compare</a>
      </div>
      <div className="fp-side__grp">Data</div>
      <div className="fp-nav">
        <a href="#"><Icon name="upload" size={16} sw={1.75}/>Upload</a>
        <a href="#"><Icon name="library" size={16} sw={1.75}/>Data library</a>
        <a href="#"><Icon name="metrics" size={16} sw={1.75}/>Metrics</a>
      </div>
    </div>
    <div className="fp-side__ft">
      <div className="fp-nav">
        <a href="#"><Icon name="settings" size={16} sw={1.75}/>Settings</a>
        <a href="#"><Icon name="help" size={16} sw={1.75}/>Get help</a>
        <a href="#"><Icon name="search" size={16} sw={1.75}/>Search<span className="fp-kbd">⌘K</span></a>
      </div>
      <div className="fp-user"><span className="fp-avatar">SN</span><span style={{minWidth:0}}><div style={{fontSize:14,fontWeight:500}}>Sophie Ng</div><div className="fp-note">Scientist · Demo lab</div></span><button className="fp-iconbtn" style={{marginLeft:"auto"}} aria-label="Account menu"><Icon name="dots" size={16}/></button></div>
    </div>
  </nav>;
}

function TopBar({mobile}){
  return <div className="fp-top" data-part="shadcn:Breadcrumb + shadcn:Command (⌘K)">
    <button className="fp-iconbtn" aria-label={mobile?"Open navigation":"Collapse sidebar"}><Icon name={mobile?"menu":"sidebar"} size={17} sw={1.75}/></button>
    <div className="fp-crumb">{!mobile&&<><a href="#" style={{color:"var(--muted-foreground)"}}>Analytics</a><Icon name="right" size={14} sw={1.9}/></>}<b>Compare</b></div>
    <span style={{flex:1}}></span>
    {mobile?<button className="fp-iconbtn" aria-label="Search"><Icon name="search" size={17} sw={1.75}/></button>
      :<div className="fp-search"><Icon name="search" size={15} sw={1.75}/>Search runs, metrics<span className="fp-kbd">⌘K</span></div>}
    <button className="fp-iconbtn" aria-label="Theme"><Icon name="sun" size={17} sw={1.75}/></button>
  </div>;
}

function PageHead({runIds,compact}){
  return <div>
    <div className="fp-row" style={{alignItems:"flex-start",gap:16}}>
      <div style={{flex:1,minWidth:0}}>
        <h1 className="fp-h1">Compare</h1>
        <div className="fp-facts" style={{marginTop:7}}>
          <span><span className="fp-mono">{runIds.length}</span> runs</span><i>·</i>
          <span><span className="fp-mono">3</span> experiments</span><i>·</i>
          <span>Singapore MSAT + Utrecht PD</span><i>·</i>
          <span>2 L · CHO-DG44</span>
        </div>
        <dl className="fp-meta" style={{marginTop:13,gap:compact?18:26,flexWrap:"wrap"}}>
          <div><dt>Runs</dt><dd>{runIds.length} of 12</dd></div>
          <div><dt>Metrics</dt><dd>4 of 23</dd></div>
          <div><dt>Window</dt><dd>0–336 h</dd></div>
        </dl>
      </div>
      {!compact&&<div className="fp-row" style={{gap:8,paddingTop:4,flex:"none"}}>
        <Button size="md"><Icon name="plus" size={15} sw={1.9}/>Add runs</Button>
        <Button variant="secondary" size="md"><Icon name="download" size={15} sw={1.75}/>Export bundle</Button>
        <Button variant="ghost" size="md" aria-label="More actions" style={{width:32,padding:0}}><Icon name="dots" size={16}/></Button>
      </div>}
    </div>
  </div>;
}

const AXIS_NOTE=<div className="fp-note" style={{marginTop:12,textWrap:"pretty"}}>Shared x-axis: elapsed hours from inoculation <span className="fp-mono">0–336</span> h — every panel holds the same domain and each run stops at its own duration. Event bands span the cohort: feed start <span className="fp-mono">36–44</span> h, induction <span className="fp-mono">66–78</span> h, harvest <span className="fp-mono">288–336</span> h.</div>;

function AppScreen({w=1440,h=1200,dark,mode="grid",cursor=186,hoverMk,menuOpen,sheet,failedId,tip,runIds=RUNS.map(r=>r.id)}){
  const content=w-240-48,panelW=(content-16)/2;
  const live=failedId?runIds.filter(id=>id!==failedId):runIds;
  return <div className={"fp-screen"+(dark?" dark":"")} style={{width:w,height:h,display:"flex"}}>
    <Side dark={dark}/>
    <div className="fp-main">
      <TopBar/>
      <div className="fp-body">
        <PageHead runIds={runIds}/>
        <div style={{marginTop:16}}><CohortStrip runIds={runIds} failedId={failedId}/></div>
        {failedId&&<div style={{marginTop:12}}><Banner action={<Button variant="secondary" size="sm"><Icon name="refresh" size={14} sw={1.9}/>Retry run</Button>}>
          {RUN_BY[failedId].name} did not load — measurements timed out after 30 s. <span className="fp-mono">5</span> of <span className="fp-mono">6</span> runs are plotted; its rows read “not loaded” in the summary.
        </Banner></div>}
        <div style={{marginTop:12}}><ChipBar/></div>
        <div style={{marginTop:12,position:"relative"}}>
          <ControlRow layout={mode}/>
          {tip&&<UnitsTip/>}
        </div>
        <div style={{marginTop:16}}>
          {mode==="overlay"
            ?<OverlayPanel w={content} runIds={live} cursor={cursor} menu={menuOpen==="overlay"}/>
            :<div className="fp-grid" style={{gridTemplateColumns:`repeat(2, ${panelW}px)`}}>
              {PRESET_GROWTH.map((mk,i)=><CPanel key={mk} mk={mk} w={panelW} runIds={live} cursor={cursor} hover={hoverMk===mk?cursor:null} menuOpen={menuOpen===mk}/>)}
            </div>}
        </div>
        {AXIS_NOTE}
        <div style={{marginTop:16}}><SummaryTable runIds={runIds} failedId={failedId} w={content}/></div>
      </div>
    </div>
    {sheet==="add"&&<AddRunsSheet/>}
  </div>;
}

function Region({w=1200,h,children,dark}){
  return <div className={"fp-screen"+(dark?" dark":"")} style={{width:w,height:h,padding:"20px 24px 24px"}}>{children}</div>;
}

function LoadingState({w=1152}){
  const panelW=(w-16)/2;
  return <div>
    <div className="fp-cohort">{RUNS.map((r,i)=><span className="fp-runchip" key={r.id}><span className="fp-swatch" style={{background:slotColor(i)}}></span><Skeleton width={r.name.length*6} height={9}/></span>)}
      <Skeleton width={92} height={26} style={{borderRadius:"var(--radius-sm)"}}/></div>
    <div className="fp-chips" style={{marginTop:12}}>{PRESET_GROWTH.map(k=><Skeleton key={k} width={METRICS[k].name.length*7+52} height={26} style={{borderRadius:"var(--radius-sm)"}}/>)}</div>
    <div className="fp-ctrls" style={{marginTop:12}}><Skeleton width={318} height={30} style={{borderRadius:"var(--radius-md)"}}/><Skeleton width={168} height={30} style={{borderRadius:"var(--radius-md)"}}/><span style={{flex:1}}></span><Skeleton width={148} height={30} style={{borderRadius:"var(--radius-md)"}}/></div>
    <div className="fp-grid" style={{marginTop:16,gridTemplateColumns:`repeat(2, ${panelW}px)`}}>
      {PRESET_GROWTH.map(k=><SkeletonPanel key={k} plotHeight={168}/>)}
    </div>
    <div className="fp-note" style={{marginTop:12}}>Loading 6 runs × 4 metrics — the grid, the gaps and the panel heights are the ones the data lands in.</div>
  </div>;
}

function Screen375({sheetOpen}){
  const w=375,content=343,panelW=343;
  const runIds=RUNS.map(r=>r.id);
  return <div className="fp-screen" style={{width:w,height:900,display:"flex",flexDirection:"column"}}>
    <TopBar mobile/>
    <div className="fp-body" style={{padding:"20px 16px 24px"}}>
      <PageHead runIds={runIds} compact/>
      <div className="fp-row" style={{gap:8,marginTop:14}}>
        <button className="fp-trigger" data-part="radix:Sheet.Trigger">
          <span className="fp-swatches">{runIds.map((id,i)=><span key={id} className="fp-swatch" style={{background:slotColor(i),width:8,height:8,borderRadius:2}}></span>)}</span>
          Cohort<span className="fp-cap"><span className="fp-mono">6</span> of <span className="fp-mono">12</span></span>
        </button>
        <Button size="md" style={{flex:"none"}}><Icon name="plus" size={15} sw={1.9}/>Add</Button>
      </div>
      <div className="fp-scrollrow" style={{marginTop:12}}>
        {PRESET_GROWTH.slice(0,2).map(k=><MetricChip key={k} mk={k}/>)}
        <span className="fp-chip" style={{opacity:.6}}>Titer<span className="fp-chip__u">g/L</span></span>
      </div>
      <div className="fp-scrollrow" style={{marginTop:10}}>
        <Segmented label="Preset" value="growth" items={[{value:"growth",label:"Growth"},{value:"metab",label:"Metabolites"},{value:"process",label:"Process"}]}/>
      </div>
      <div className="fp-row" style={{marginTop:10,gap:8}}>
        <button className="fp-select" style={{flex:1,justifyContent:"flex-start"}} data-part="radix:Select.Trigger"><Icon name="clock" size={14} sw={1.9}/>Align to inoculation<Icon name="chevron" size={13} sw={2}/></button>
        <Segmented label="Layout" value="grid" items={[{value:"grid",label:"Grid",icon:<Icon name="grid" size={13} sw={1.9}/>},{value:"overlay",label:"Overlay",icon:<Icon name="overlay" size={13} sw={1.9}/>}]}/>
      </div>
      <div className="fp-grid" style={{marginTop:14,gridTemplateColumns:`${panelW}px`}}>
        {PRESET_GROWTH.slice(0,2).map(mk=><CPanel key={mk} mk={mk} w={panelW} runIds={runIds} cursor={186} hover={null}/>)}
      </div>
      <div className="fp-card" style={{marginTop:14,width:content}}>
        <div className="fp-card__hd"><span className="fp-card__ttl">Cohort summary</span><span style={{flex:1}}></span><button className="fp-addcol"><Icon name="plus" size={12} sw={2}/>Column</button></div>
        <div className="fp-tblwrap"><table className="fp-tbl" data-part="TanStack Table — scrolls in its own container">
          <thead><tr><Th className="stick">Run</Th><Th numeric>Duration</Th><Th numeric>Titer<span className="fp-th__unit">g/L</span><span className="fp-agg">· last</span></Th><Th numeric>VCD<span className="fp-th__unit">10⁶ cells/mL</span><span className="fp-agg">· max</span></Th></tr></thead>
          <tbody>{runIds.slice(0,4).map(id=>{const r=RUN_BY[id],t=agg("titer",id,"last"),v=agg("vcd",id,"max");
            return <tr key={id}><Td className="stick" strong><span className="fp-runcell"><span className="fp-swatch" style={{background:runColor(id)}}></span>{r.name}</span></Td>
              <Td numeric mono>{durText(r.dur)}</Td><Td numeric mono>{t.toFixed(2)}</Td><Td numeric mono>{v==null?<span className="fp-note">cells/mL</span>:v.toFixed(1)}</Td></tr>;})}</tbody>
        </table></div>
      </div>
    </div>
    {sheetOpen&&<CohortSheet runIds={runIds}/>}
  </div>;
}

/* ---- canvas frames ---- */
function Frame({label,note,children,left,top}){
  return <div className="fp-frame" style={{left,top}}>
    <div className="fp-label">{label}<span>{note}</span></div>
    {children}
  </div>;
}

const FRAMES=[
  {left:40,top:40,label:"1440 · light · Grid",note:"6 runs overlaid per metric · linked cursor at t = 186 h with one hover card",el:<AppScreen h={1240} hoverMk="vcd"/>},
  {left:40,top:1400,label:"1440 · dark · Overlay",note:"one chart, one axis group, two y-axes · per-panel menu open",el:<AppScreen dark mode="overlay" h={1060} menuOpen="overlay"/>},
  {left:40,top:2560,label:"1440 · light · Add runs sheet",note:"search + Runs-list filters + status chips · cap explained inline",el:<AppScreen h={1240} sheet="add" hoverMk={null}/>},
  {left:1560,top:40,label:"Loading",note:"skeleton is the real grid — same columns, gaps, panel heights, no pulse",el:<Region h={760}><LoadingState/></Region>},
  {left:1560,top:880,label:"One run failed",note:"a condition spanning panels is a banner; the other 5 runs keep rendering",el:<AppScreen h={1300} failedId="u1001" hoverMk={null}/>},
  {left:1560,top:2260,label:"Empty",note:"one treatment: icon + heading + one sentence + one action, then recent cohorts",el:<Region h={470}>
    <EmptyState icon={<Icon name="chart" size={26} sw={1.6}/>} title="Pick 2–12 runs to compare" action={<Button><Icon name="plus" size={15} sw={1.9}/>Add runs</Button>} style={{padding:"36px 24px"}}>
      Every run keeps one colour across its chip, every panel and the summary table, so a cohort reads the same everywhere.
    </EmptyState>
    <div style={{marginTop:16}}><RecentCohorts/></div>
  </Region>},
  {left:1560,top:2800,label:"Add runs · at the cap",note:"12 of 12 — the list stays live; adding asks which run to drop",el:<div className="fp-screen" style={{width:400,padding:0}}><AddRunsSheet inline atCap/></div>},
  {left:3080,top:40,label:"375 · light",note:"cohort collapses to a trigger, panels stack, Add stays visible",el:<Screen375/>},
  {left:3080,top:1040,label:"375 · cohort sheet",note:"the cohort strip becomes a Sheet — remove a run, or add",el:<Screen375 sheetOpen/>}
];

FRAMES.forEach((f,i)=>{
  const d=document.createElement("div");
  d.className="fp-frame";d.style.left=f.left+"px";d.style.top=f.top+"px";
  document.body.appendChild(d);
  ReactDOM.createRoot(d).render(<><div className="fp-label">{f.label}<span>{f.note}</span></div>{f.el}</>);
});
