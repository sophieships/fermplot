import React from "react";
(function(){if(typeof document==="undefined"||document.getElementById("fp-metricchip-css"))return;const s=document.createElement("style");s.id="fp-metricchip-css";s.textContent=`
.fp-mc{display:inline-flex;align-items:center;gap:6px;height:26px;padding:0 4px 0 8px;border:1px solid var(--border);border-radius:var(--radius-sm,4px);background:var(--card);font-family:var(--font-sans);font-size:var(--text-caption,12px);font-weight:var(--weight-medium,500);color:var(--foreground);white-space:nowrap}
.fp-mc--fixed{padding-right:8px}
.fp-mc__sw{width:12px;height:3px;border-radius:2px;flex:none}
.fp-mc__u{font-family:var(--font-mono);font-weight:var(--weight-regular,400);color:var(--muted-foreground)}
.fp-mc__x{width:18px;height:18px;display:inline-flex;align-items:center;justify-content:center;border:none;border-radius:3px;background:transparent;color:var(--muted-foreground);cursor:pointer;padding:0;transition:background-color .12s ease,color .12s ease}
.fp-mc__x:hover{background:var(--accent);color:var(--accent-foreground)}
.fp-mc__x:focus-visible{outline:2px solid var(--ring);outline-offset:2px}
`;document.head.appendChild(s);})();
const XI=<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M18 6l-12 12"></path><path d="M6 6l12 12"></path></svg>;
export function MetricChip({label,unit,slot,swatch,onRemove,removeLabel,style,...rest}){
  const sw=swatch||(slot?`var(--chart-${((slot-1)%8)+1})`:null);
  return <span className={`fp-mc${onRemove?"":" fp-mc--fixed"}`} style={style} {...rest}>
    {sw?<span className="fp-mc__sw" style={{background:sw}}></span>:null}
    <span>{label}</span>
    {unit?<span className="fp-mc__u">{unit}</span>:null}
    {onRemove?<button type="button" className="fp-mc__x" aria-label={removeLabel||`Remove ${typeof label==="string"?label:"metric"}`} onClick={onRemove}>{XI}</button>:null}
  </span>;
}
