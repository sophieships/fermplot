import React from "react";
(function(){if(typeof document==="undefined"||document.getElementById("fp-metricpanel-css"))return;const s=document.createElement("style");s.id="fp-metricpanel-css";s.textContent=`
.fp-mp{background:var(--card);border:1px solid var(--border);border-radius:var(--radius-lg,8px);padding:10px 12px;position:relative;font-family:var(--font-sans);color:var(--foreground)}
.fp-mp__hd{display:flex;align-items:center;gap:6px;height:24px;margin-bottom:4px}
.fp-mp__sw{width:12px;height:3px;border-radius:2px;flex:none}
.fp-mp__ttl{font-size:var(--text-body,14px);font-weight:var(--weight-medium,500);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.fp-mp__u{font-family:var(--font-mono);font-size:var(--text-caption,12px);color:var(--muted-foreground);white-space:nowrap}
.fp-mp__menu{width:24px;height:24px;margin-left:auto;display:inline-flex;align-items:center;justify-content:center;border:none;border-radius:var(--radius-sm,4px);background:transparent;color:var(--muted-foreground);cursor:pointer;transition:background-color .12s ease,color .12s ease}
.fp-mp__menu:hover{background:var(--accent);color:var(--accent-foreground)}
.fp-mp__menu:focus-visible{outline:2px solid var(--ring);outline-offset:2px}
.fp-mp__ft{font-size:var(--text-caption,12px);line-height:18px;color:var(--muted-foreground);margin-top:5px;display:flex;gap:6px;align-items:baseline}
.fp-mp__err{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:10px;height:168px}
.fp-mp__errmsg{font-size:var(--text-caption,12px);padding:4px 8px;border-radius:var(--radius-sm,4px);color:var(--error);background:var(--error-bg);border:1px solid color-mix(in srgb, var(--error) 40%, transparent)}
.fp-mp__retry{height:28px;padding:0 10px;border:1px solid var(--border);border-radius:var(--radius-md,6px);background:var(--secondary);color:var(--secondary-foreground);font-family:inherit;font-size:var(--text-body,14px);font-weight:var(--weight-medium,500);cursor:pointer;transition:background-color .12s ease}
.fp-mp__retry:hover{background:color-mix(in srgb, var(--secondary) 88%, var(--foreground))}
.fp-mp__retry:focus-visible{outline:2px solid var(--ring);outline-offset:2px}
`;document.head.appendChild(s);})();
const DOTS=<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><circle cx="12" cy="5" r="1"></circle><circle cx="12" cy="12" r="1"></circle><circle cx="12" cy="19" r="1"></circle></svg>;
export function MetricPanel({title,unit,swatch,onMenu,menuLabel="Panel options",footnote,error,onRetry,retryLabel="Retry panel",children,style,...rest}){
  return <div className="fp-mp" style={style} {...rest}>
    <div className="fp-mp__hd">
      {swatch?<span className="fp-mp__sw" style={{background:swatch}}></span>:null}
      <span className="fp-mp__ttl">{title}</span>
      {unit?<span className="fp-mp__u">{unit}</span>:null}
      {onMenu?<button type="button" className="fp-mp__menu" aria-label={menuLabel} onClick={onMenu}>{DOTS}</button>:null}
    </div>
    {error?<div className="fp-mp__err"><span className="fp-mp__errmsg">{error}</span>{onRetry?<button type="button" className="fp-mp__retry" onClick={onRetry}>{retryLabel}</button>:null}</div>:children}
    {footnote?<div className="fp-mp__ft">{footnote}</div>:null}
  </div>;
}
