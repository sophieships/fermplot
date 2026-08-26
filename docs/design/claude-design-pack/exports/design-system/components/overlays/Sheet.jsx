import React from "react";
(function(){if(typeof document==="undefined"||document.getElementById("fp-sheet-css"))return;const s=document.createElement("style");s.id="fp-sheet-css";s.textContent=`
.fp-sheet-overlay{position:fixed;inset:0;background:rgba(15,23,32,.35);z-index:100;display:flex;justify-content:flex-end}
.fp-sheet-overlay--inline{position:relative;inset:auto;border-radius:var(--radius-lg)}
.fp-sheet{background:var(--card);color:var(--card-foreground);border-left:1px solid var(--border);display:flex;flex-direction:column;height:100%;font-family:var(--font-sans);box-shadow:-4px 0 16px rgba(15,23,32,.12)}
.fp-sheet__head{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:14px 20px;border-bottom:1px solid var(--border)}
.fp-sheet__title{font-size:var(--text-body,14px);font-weight:var(--weight-display,600);margin:0}
.fp-sheet__close{appearance:none;background:none;border:none;color:var(--muted-foreground);cursor:pointer;font-size:var(--text-body,14px);padding:2px;border-radius:var(--radius-sm)}
.fp-sheet__close:hover{color:var(--foreground);background:var(--accent)}
.fp-sheet__body{padding:16px 20px;font-size:var(--text-body,14px);overflow:auto;flex:1}
.fp-sheet__foot{display:flex;justify-content:flex-end;gap:8px;padding:12px 20px;border-top:1px solid var(--border)}
`;document.head.appendChild(s);})();
export function Sheet({open=true,onClose,title,children,footer,width=400,inline=false}){
  if(!open)return null;
  return <div className={`fp-sheet-overlay${inline?" fp-sheet-overlay--inline":""}`} onClick={e=>{if(e.target===e.currentTarget&&onClose)onClose();}}>
    <div className="fp-sheet" role="dialog" aria-modal={!inline} style={{width,maxWidth:"calc(100vw - 48px)",height:inline?"auto":"100%"}}>
      <div className="fp-sheet__head"><h2 className="fp-sheet__title">{title}</h2>
        {onClose?<button className="fp-sheet__close" aria-label="Close" onClick={onClose}><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M18 6l-12 12"></path><path d="M6 6l12 12"></path></svg></button>:null}</div>
      <div className="fp-sheet__body">{children}</div>
      {footer?<div className="fp-sheet__foot">{footer}</div>:null}
    </div>
  </div>;
}
