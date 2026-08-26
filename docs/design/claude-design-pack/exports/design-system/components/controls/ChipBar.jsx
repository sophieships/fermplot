import React from "react";
(function(){if(typeof document==="undefined"||document.getElementById("fp-chipbar-css"))return;const s=document.createElement("style");s.id="fp-chipbar-css";s.textContent=`
.fp-cb{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.fp-cb__add{display:inline-flex;align-items:center;gap:5px;height:26px;padding:0 8px;border:1px dashed var(--border);border-radius:var(--radius-sm,4px);background:transparent;color:var(--primary);font-family:var(--font-sans);font-size:var(--text-caption,12px);font-weight:var(--weight-medium,500);cursor:pointer;transition:background-color .12s ease,border-color .12s ease}
.fp-cb__add:hover{background:var(--accent);border-color:var(--primary)}
.fp-cb__add:focus-visible{outline:2px solid var(--ring);outline-offset:2px}
`;document.head.appendChild(s);})();
const PLUS=<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 5v14"></path><path d="M5 12h14"></path></svg>;
export function ChipBar({children,onAdd,addLabel="Add metric",style,...rest}){
  return <div className="fp-cb" style={style} {...rest}>
    {children}
    {onAdd?<button type="button" className="fp-cb__add" onClick={onAdd}>{PLUS}{addLabel}</button>:null}
  </div>;
}
