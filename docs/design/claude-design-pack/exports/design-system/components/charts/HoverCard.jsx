import React from "react";
(function(){if(typeof document==="undefined"||document.getElementById("fp-hovercard-css"))return;const s=document.createElement("style");s.id="fp-hovercard-css";s.textContent=`
.fp-hc{width:304px;background:var(--popover);color:var(--popover-foreground);border:1px solid var(--border);border-radius:var(--radius-md,6px);box-shadow:0 1px 3px color-mix(in srgb, var(--foreground) 12%, transparent);padding:7px 9px 8px;font-family:var(--font-sans)}
.fp-hc__hd{display:flex;align-items:baseline;justify-content:space-between;gap:8px;padding-bottom:5px;border-bottom:1px solid var(--border)}
.fp-hc__ttl{font-family:var(--font-mono);font-size:var(--text-mono,13px);font-weight:var(--weight-medium,500);font-variant-numeric:tabular-nums;white-space:nowrap}
.fp-hc__meta{font-family:var(--font-mono);font-size:var(--text-caption,12px);font-variant-numeric:tabular-nums;color:var(--muted-foreground);white-space:nowrap}
.fp-hc__r{display:grid;grid-template-columns:12px 1fr auto 14px;align-items:center;gap:7px;height:21px;font-size:var(--text-caption,12px)}
.fp-hc__sw{width:12px;height:3px;border-radius:2px}
.fp-hc__v{font-family:var(--font-mono);font-size:var(--text-mono,13px);font-variant-numeric:tabular-nums;text-align:right;white-space:nowrap}
.fp-hc__u{font-size:var(--text-caption,12px);color:var(--muted-foreground)}
.fp-hc__ft{margin-top:5px;padding-top:5px;border-top:1px solid var(--border);font-size:var(--text-caption,12px);color:var(--muted-foreground)}
.fp-hc__q{font-family:var(--font-mono);font-weight:700;font-size:var(--text-caption,12px);text-align:center}
`;document.head.appendChild(s);})();
const Q={good:{g:"\u2713",c:"--quality-good"},suspect:{g:"!",c:"--quality-suspect"},bad:{g:"\u2715",c:"--quality-bad"}};
export function HoverCard({title,meta,rows=[],footer,style,...rest}){
  return <div className="fp-hc" role="tooltip" style={style} {...rest}>
    <div className="fp-hc__hd"><span className="fp-hc__ttl">{title}</span>{meta?<span className="fp-hc__meta">{meta}</span>:null}</div>
    {rows.map((r,i)=>{const q=r.quality?Q[r.quality]:null;
      return <div key={i} className="fp-hc__r">
        <span className="fp-hc__sw" style={{background:r.swatch||`var(--chart-${((r.slot??i+1)-1)%8+1})`}}></span>
        <span style={{overflow:"hidden",whiteSpace:"nowrap",textOverflow:"ellipsis"}}>{r.label}</span>
        <span className="fp-hc__v">{r.value}{r.unit?<span className="fp-hc__u"> {r.unit}</span>:null}</span>
        {q?<span className="fp-hc__q" style={{color:`var(${q.c})`}} title={r.quality}>{q.g}</span>:<span></span>}
      </div>;})}
    {footer?<div className="fp-hc__ft">{footer}</div>:null}
  </div>;
}
