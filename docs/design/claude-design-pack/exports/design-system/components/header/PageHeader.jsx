import React from "react";
(function(){if(typeof document==="undefined"||document.getElementById("fp-pageheader-css"))return;const s=document.createElement("style");s.id="fp-pageheader-css";s.textContent=`
.fp-ph{font-family:var(--font-sans);color:var(--foreground)}
.fp-ph__top{display:flex;align-items:flex-start;gap:16px}
.fp-ph__t{display:flex;align-items:center;gap:10px;flex-wrap:wrap;min-width:0}
.fp-ph__h1{font-size:var(--text-hero,30px);font-weight:var(--weight-display,600);letter-spacing:-.015em;line-height:1.1;margin:0;overflow-wrap:anywhere}
.fp-ph__facts{margin-top:7px;font-size:var(--text-caption,12px);color:var(--muted-foreground);display:flex;flex-wrap:wrap;gap:0 8px;align-items:baseline}
.fp-ph__m{font-family:var(--font-mono);font-size:var(--text-mono,13px);font-variant-numeric:tabular-nums}
.fp-ph__sep{color:color-mix(in srgb, var(--muted-foreground) 55%, transparent)}
.fp-ph__meta{margin-top:13px;display:flex;gap:26px}
.fp-ph__meta dt{font-size:var(--text-caption,12px);color:var(--muted-foreground);margin:0 0 1px}
.fp-ph__meta dd{margin:0;font-family:var(--font-mono);font-size:var(--text-mono,13px);font-variant-numeric:tabular-nums}
.fp-ph__actions{margin-left:auto;display:flex;gap:8px;flex:none;align-items:center}
`;document.head.appendChild(s);})();
export function PageHeader({title,status,facts=[],meta=[],actions,style,...rest}){
  return <header className="fp-ph" style={style} {...rest}>
    <div className="fp-ph__top">
      <div style={{minWidth:0}}>
        <div className="fp-ph__t"><h1 className="fp-ph__h1">{title}</h1>{status||null}</div>
        {facts.length?<div className="fp-ph__facts">{facts.map((f,i)=><React.Fragment key={i}>{i>0?<span className="fp-ph__sep">·</span>:null}{f&&f.mono?<span className="fp-ph__m">{f.label}</span>:<span>{f&&f.label!==undefined?f.label:f}</span>}</React.Fragment>)}</div>:null}
      </div>
      {actions?<div className="fp-ph__actions">{actions}</div>:null}
    </div>
    {meta.length?<dl className="fp-ph__meta">{meta.map((m,i)=><div key={i}><dt>{m.label}</dt><dd>{m.value}</dd></div>)}</dl>:null}
  </header>;
}
