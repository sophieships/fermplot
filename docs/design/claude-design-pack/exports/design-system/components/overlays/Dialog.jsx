import React from "react";
(function(){if(typeof document==="undefined"||document.getElementById("fp-dlg-css"))return;const s=document.createElement("style");s.id="fp-dlg-css";s.textContent=`
.fp-overlay{position:fixed;inset:0;background:rgba(15,23,32,.5);z-index:100;display:flex;align-items:center;justify-content:center}
.fp-overlay--inline{position:relative;inset:auto;padding:24px;border-radius:var(--radius-lg)}
.fp-dialog{background:var(--card);color:var(--card-foreground);border:1px solid var(--border);border-radius:var(--radius-lg);box-shadow:0 8px 24px rgba(15,23,32,.18);display:flex;flex-direction:column;max-height:85vh;font-family:var(--font-sans)}
.fp-dialog__head{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:14px 20px;border-bottom:1px solid var(--border)}
.fp-dialog__title{font-size:var(--text-body,14px);font-weight:var(--weight-display,600);margin:0}
.fp-dialog__close{appearance:none;background:none;border:none;color:var(--muted-foreground);cursor:pointer;font-size:var(--text-body,14px);padding:2px;border-radius:var(--radius-sm)}
.fp-dialog__close:hover{color:var(--foreground);background:var(--accent)}
.fp-dialog__body{padding:16px 20px;font-size:var(--text-body,14px);overflow:auto}
.fp-dialog__foot{display:flex;justify-content:flex-end;gap:8px;padding:12px 20px;border-top:1px solid var(--border)}
`;document.head.appendChild(s);})();
export function Dialog({open=true,onClose,title,children,footer,width=440,inline=false}){
  if(!open)return null;
  return <div className={`fp-overlay${inline?" fp-overlay--inline":""}`} onClick={e=>{if(e.target===e.currentTarget&&onClose)onClose();}}>
    <div className="fp-dialog" role="dialog" aria-modal={!inline} style={{width,maxWidth:"calc(100vw - 48px)"}}>
      <div className="fp-dialog__head"><h2 className="fp-dialog__title">{title}</h2>
        {onClose?<button className="fp-dialog__close" aria-label="Close" onClick={onClose}><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M18 6l-12 12"></path><path d="M6 6l12 12"></path></svg></button>:null}</div>
      <div className="fp-dialog__body">{children}</div>
      {footer?<div className="fp-dialog__foot">{footer}</div>:null}
    </div>
  </div>;
}
