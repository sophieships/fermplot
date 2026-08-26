import React from "react";
(function(){if(typeof document==="undefined"||document.getElementById("fp-emptystate-css"))return;const s=document.createElement("style");s.id="fp-emptystate-css";s.textContent=`
.fp-es{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:8px;text-align:center;border:1px dashed var(--border);border-radius:var(--radius-lg,8px);background:var(--card);padding:48px 24px;font-family:var(--font-sans)}
.fp-es__ic{color:var(--muted-foreground)}
.fp-es__ttl{font-size:var(--text-body,14px);font-weight:var(--weight-medium,500);color:var(--foreground)}
.fp-es__s{font-size:var(--text-body,14px);color:var(--muted-foreground);max-width:420px;text-wrap:pretty}
.fp-es__a{margin-top:6px}
`;document.head.appendChild(s);})();
const CHART=<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M4 19h16"></path><path d="M4 15l4 -6l4 2l4 -5l4 4"></path></svg>;
export function EmptyState({icon,title,action,children,style,...rest}){
  return <div className="fp-es" style={style} {...rest}>
    <span className="fp-es__ic">{icon??CHART}</span>
    {title?<div className="fp-es__ttl">{title}</div>:null}
    {children?<p className="fp-es__s" style={{margin:0}}>{children}</p>:null}
    {action?<div className="fp-es__a">{action}</div>:null}
  </div>;
}
