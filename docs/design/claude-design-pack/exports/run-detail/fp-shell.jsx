/* fermPlot run detail — app shell, page header, data tab, screen assembly */
const {Badge:B2,Button:Btn,Input:Inp,Checkbox:Chk,Tabs:DsTabs}=window.FermPlotDesignSystem_1d2a06;
const RUN="fp-mab-411_singapore_1000";
const TAB_ITEMS=[{value:"overview",label:"Overview"},{value:"data",label:"Data"},{value:"analysis",label:"Analysis"},{value:"assays",label:"Assays",count:26},{value:"quality",label:"Quality",count:3},{value:"mappings",label:"Mappings",count:23},{value:"events",label:"Events",count:4}];
const NAV=[{k:"dashboard",l:"Dashboard"},{k:"runs",l:"Runs",on:true},{k:"analytics",l:"Analytics",sub:["Overview","Compare"]}];
const NAV_DATA=[{k:"upload",l:"Upload"},{k:"library",l:"Data library"},{k:"metrics",l:"Metrics"}];

function Sidebar({dark}){
  return <nav className="fp-side" style={{width:240}} aria-label="Sections" data-part="shadcn:Sidebar (nav)">
    <div className="fp-side__brand"><img src={dark?"assets/logo-dark.svg":"assets/logo.svg"} width="18" height="18" alt=""/><span className="fp-side__wm">fermPlot</span></div>
    <div style={{paddingTop:8}}>
      <div className="fp-nav">
        {NAV.map(n=><React.Fragment key={n.k}>
          <a href="#" className={n.on?"on":""}><Icon name={n.k} size={17} sw={1.75}/>{n.l}{n.sub&&<span style={{marginLeft:"auto",color:"var(--muted-foreground)"}}><Icon name="chevronD" size={14} sw={1.75}/></span>}</a>
          {n.sub&&n.sub.map(s=><a href="#" className="sub" key={s}>{s}</a>)}
        </React.Fragment>)}
      </div>
      <div className="fp-side__grp">Data</div>
      <div className="fp-nav">{NAV_DATA.map(n=><a href="#" key={n.k}><Icon name={n.k} size={17} sw={1.75}/>{n.l}</a>)}</div>
    </div>
    <div className="fp-side__ft">
      <div className="fp-nav">
        <a href="#"><Icon name="settings" size={17} sw={1.75}/>Settings</a>
        <a href="#"><Icon name="help" size={17} sw={1.75}/>Get help</a>
        <a href="#"><Icon name="search" size={17} sw={1.75}/>Search<span className="fp-kbd">⌘K</span></a>
      </div>
      <div className="fp-user">
        <span className="fp-avatar">SN</span>
        <span style={{minWidth:0}}>
          <span style={{display:"block",fontSize:14,fontWeight:500,lineHeight:1.25}}>Sophie Ng</span>
          <span className="fp-note" style={{display:"block",lineHeight:1.25}}>Scientist · Demo lab</span>
        </span>
        <button className="fp-iconbtn" style={{marginLeft:"auto"}} aria-label="Workspace menu"><Icon name="dots" size={16}/></button>
      </div>
    </div>
  </nav>;
}

function Rail({dark}){
  const items=[...NAV,...NAV_DATA];
  return <nav className="fp-side" style={{width:56,alignItems:"center"}} aria-label="Sections" data-part="shadcn:Sidebar (icon rail)">
    <div className="fp-side__brand" style={{padding:0,justifyContent:"center",width:"100%"}}><img src={dark?"assets/logo-dark.svg":"assets/logo.svg"} width="18" height="18" alt="fermPlot"/></div>
    <div className="fp-nav" style={{padding:"8px 0",alignItems:"center",gap:2}}>
      {items.map(n=><a href="#" key={n.k} className={n.on?"on":""} style={{width:32,height:32,justifyContent:"center",padding:0}} aria-label={n.l}><Icon name={n.k} size={17} sw={1.75}/></a>)}
    </div>
    <div className="fp-side__ft" style={{width:"100%"}}>
      <div className="fp-nav" style={{alignItems:"center",gap:2}}>
        {["settings","help","search"].map(k=><a href="#" key={k} style={{width:32,height:32,justifyContent:"center",padding:0}} aria-label={k}><Icon name={k} size={17} sw={1.75}/></a>)}
      </div>
      <div style={{display:"flex",justifyContent:"center",marginTop:8,paddingTop:8,borderTop:"1px solid var(--sidebar-border)"}}><span className="fp-avatar">SN</span></div>
    </div>
  </nav>;
}

function TopBar({dark,mobile}){
  return <header className="fp-top" data-part="shadcn:Breadcrumb + Command (⌘K)">
    <button className="fp-iconbtn" aria-label={mobile?"Open navigation":"Collapse sidebar"}><Icon name={mobile?"menu":"sidebar"} size={17} sw={1.75}/></button>
    <div className="fp-crumb"><a href="#">Runs</a><Icon name="chevronR" size={13} sw={2}/><b style={{maxWidth:mobile?150:"none",overflow:"hidden",textOverflow:"ellipsis",whiteSpace:"nowrap",display:"inline-block"}}>{RUN}</b></div>
    <span style={{flex:1}}></span>
    {mobile?<button className="fp-iconbtn" aria-label="Search"><Icon name="search" size={17} sw={1.75}/></button>
      :<div className="fp-search"><Icon name="search" size={15} sw={1.75}/>Search runs, metrics<span className="fp-kbd">⌘K</span></div>}
    <button className="fp-iconbtn" aria-label="Theme"><Icon name={dark?"moon":"sun"} size={17} sw={1.75}/></button>
  </header>;
}

function OverflowMenu({archive}){
  return <div className="fp-pop" style={{top:36,right:0,width:archive?312:196,padding:archive?0:"4px 0"}} role="menu" data-part="radix:DropdownMenu.Content">
    {archive
      ?<div style={{padding:"10px 12px 12px"}}>
        <div style={{fontSize:14,fontWeight:500}}>Archive run {RUN}?</div>
        <div className="fp-note" style={{marginTop:4}}>It stays in Compare and exports until it is restored. Reason is required.</div>
        <div className="fp-note" style={{margin:"10px 0 3px"}}>Reason</div>
        <Inp defaultValue="Superseded by _1004 re-run" style={{width:"100%"}}/>
        <div className="fp-row" style={{gap:6,marginTop:10,justifyContent:"flex-end"}}>
          <Btn variant="ghost" size="sm">Cancel</Btn><Btn size="sm">Archive run</Btn>
        </div>
      </div>
      :<React.Fragment>
        <button className="fp-mi" role="menuitem"><Icon name="pencil" size={15} sw={1.75}/>Rename run</button>
        <button className="fp-mi" role="menuitem"><Icon name="archive" size={15} sw={1.75}/>Archive run…</button>
      </React.Fragment>}
  </div>;
}

function RunHeader({mobile,overflow}){
  const facts=[["Process scale-up study",0],["FP-MAB-411",1],["Singapore MSAT",0],["2 L",1],["CHO-DG44",1]];
  const meta=[["Started","19 Feb 2025, 20:00 SGT"],["Ended","4 Mar 2025, 20:00 SGT"],["Duration","13 d 0 h · 312 h"]];
  const actions=<div className="fp-row" style={{gap:8,flex:mobile?1:"none"}}>
    <Btn style={mobile?{flex:1}:null}><Icon name="compare" size={15} sw={1.75}/>Compare</Btn>
    <Btn variant="secondary" style={mobile?{flex:1}:null}><Icon name="download" size={15} sw={1.75}/>Export bundle</Btn>
    <span style={{position:"relative"}}>
      <Btn variant="ghost" aria-label="More run actions" style={{width:32,padding:0,border:"1px solid var(--border)"}}><Icon name="dots" size={16}/></Btn>
      {overflow&&<OverflowMenu archive={overflow==="archive"}/>}
    </span>
  </div>;
  return <div>
    <div className="fp-row" style={{alignItems:"flex-start",gap:16}}>
      <div style={{minWidth:0,flex:1}}>
        <div className="fp-row" style={{gap:10,flexWrap:"wrap"}}>
          <h1 className="fp-h1" style={{overflowWrap:"anywhere"}}>{RUN}</h1>
          <B2 variant="completed" style={{marginTop:6}}/>
        </div>
        <div className="fp-facts" style={{marginTop:7}}>
          {facts.map(([f,m],i)=><React.Fragment key={f}>{i?<i>·</i>:null}<span className={m?"fp-mono":""}>{f}</span></React.Fragment>)}
        </div>
      </div>
      {!mobile&&actions}
    </div>
    <dl className="fp-meta" style={{marginTop:13,marginBottom:0,flexWrap:"wrap",gap:mobile?"10px 22px":"0 26px"}}>
      {meta.map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}
    </dl>
    {mobile&&<div style={{marginTop:14,display:"flex"}}>{actions}</div>}
  </div>;
}

function ControlsRow({keys,mobile,picker,panelsMode}){
  return <div style={{marginTop:16}}>
    <div className="fp-row" style={{gap:8,alignItems:"flex-start",position:"relative"}}>
      <div className="fp-chips" style={mobile?{flexWrap:"nowrap",overflowX:"auto",paddingBottom:2}:null}>
        {keys.map((k,i)=><Chip key={k} mk={k} slot={i}/>)}
        {!mobile&&<span style={{position:"relative"}}><button className="fp-addbtn"><Icon name="plus" size={13} sw={2.2}/>Add metric</button>{picker&&<MetricPicker top={32} left={0}/>}</span>}
      </div>
      {mobile&&<span style={{position:"relative",flex:"none"}}><button className="fp-addbtn"><Icon name="plus" size={13} sw={2.2}/>Add</button></span>}
    </div>
    <div className="fp-row" style={{gap:12,marginTop:12,flexWrap:"wrap"}}>
      <Segmented label="Metric preset" value="Growth" items={["Growth","Metabolites","Process","Gases","Custom"].map(v=>({v,label:v}))}/>
      <Chk label="Show all 23 metrics"/>
      <span style={{flex:1}}></span>
      <Segmented label="X axis" value="elapsed" items={[{v:"elapsed",label:"Elapsed h"},{v:"clock",label:"Clock time"}]}/>
      <Segmented label="Layout" value={panelsMode} items={[{v:"panels",label:"Panels",icon:"panels"},{v:"overlay",label:"Overlay",icon:"overlay"}]}/>
    </div>
  </div>;
}

function GridFootnote(){
  return <div className="fp-note" style={{marginTop:12,display:"flex",gap:8,flexWrap:"wrap"}}>
    <span>Shared x-axis: elapsed hours from inoculation <span className="fp-mono">0–312 h</span>.</span>
    <span>Band: production <span className="fp-mono">72–312 h</span>.</span>
    <span>Orange rules mark run events; hollow markers are assay points flagged suspect.</span>
  </div>;
}

function DataTab({w,cols,keys,cursor,hover,picker,state,mobile,panelMenu}){
  const contentW=w,pw=Math.floor((contentW-(cols-1)*16)/cols);
  const skeleton=state==="skeleton";
  return <div>
    {skeleton
      ?<div style={{marginTop:16}}>
        <div className="fp-row" style={{gap:6}}>{[132,118,86,104].map((x,i)=><span key={i} className="fp-skel" style={{width:x,height:26,borderRadius:4}}></span>)}<span className="fp-skel" style={{width:92,height:26,borderRadius:4,opacity:.6}}></span></div>
        <div className="fp-row" style={{gap:12,marginTop:12}}><span className="fp-skel" style={{width:322,height:30,borderRadius:6}}></span><span className="fp-skel" style={{width:150,height:16}}></span><span style={{flex:1}}></span><span className="fp-skel" style={{width:170,height:30,borderRadius:6}}></span></div>
      </div>
      :<ControlsRow keys={keys} mobile={mobile} picker={picker} panelsMode={state==="overlay"?"overlay":"panels"}/>}
    {state==="partial"&&<div className="fp-banner" style={{marginTop:14}}><Icon name="alert" size={16} sw={1.9}/><span><b style={{fontWeight:500}}>1 of 4 panels failed to load.</b> Titer <span className="fp-mono">g/L</span> timed out; the other three panels are current as of 20:04 SGT.</span><span style={{flex:1}}></span><Btn variant="ghost" size="sm" style={{color:"var(--error)"}}><Icon name="refresh" size={14} sw={1.75}/>Retry failed panel</Btn></div>}
    {state==="empty"
      ?<div style={{marginTop:16}}><EmptyState h={cols===1?260:340}/></div>
      :state==="overlay"
      ?<div style={{marginTop:16}}><OverlayChart w={contentW}/></div>
      :<div className="fp-grid" style={{marginTop:16,gridTemplateColumns:`repeat(${cols},${pw}px)`}}>
        {keys.map((k,i)=>skeleton
          ?<SkeletonPanel key={k} w={pw}/>
          :<Panel key={k} mk={k} slot={i} w={pw} cursor={cursor} hover={hover&&i===0} menuOpen={panelMenu===i} failed={state==="partial"&&i===2}/>)}
      </div>}
    {state!=="empty"&&!skeleton&&<GridFootnote/>}
  </div>;
}

function Screen({w,h,dark,nav="full",state="ok",cursor=186,hover=false,picker=false,overflow=null,panelMenu=-1,keys=PRESETS.Growth,cols=3}){
  const mobile=nav==="none";
  const sw=nav==="full"?240:nav==="rail"?56:0;
  const padX=mobile?16:24;
  return <div className={"fp-screen"+(dark?" dark":"")} style={{width:w,height:h,display:"flex"}}>
    {nav==="full"&&<Sidebar dark={dark}/>}
    {nav==="rail"&&<Rail dark={dark}/>}
    <div className="fp-main">
      <TopBar dark={dark} mobile={mobile}/>
      <div className="fp-body" style={{padding:`20px ${padX}px 24px`}}>
        <RunHeader mobile={mobile} overflow={overflow}/>
        <div style={{marginTop:16,overflowX:mobile?"auto":"visible"}}><DsTabs items={TAB_ITEMS} value="data" data-part="radix:Tabs.List"/></div>
        <DataTab w={w-sw-padX*2} cols={cols} keys={keys} cursor={cursor} hover={hover} picker={picker} state={state} mobile={mobile} panelMenu={panelMenu}/>
      </div>
    </div>
  </div>;
}

/* content-area-only frame for state studies (no chrome) */
function StateFrame({w,h,dark,state,cols=3,keys=PRESETS.Growth,panelMenu=-1}){
  return <div className={"fp-screen"+(dark?" dark":"")} style={{width:w,height:h,padding:"20px 24px"}}>
    <DataTab w={w-48} cols={cols} keys={keys} cursor={state==="skeleton"||state==="empty"?null:186} state={state} panelMenu={panelMenu}/>
  </div>;
}

Object.assign(window,{Sidebar,Rail,TopBar,RunHeader,OverflowMenu,ControlsRow,DataTab,Screen,StateFrame,RUN,TAB_ITEMS});
