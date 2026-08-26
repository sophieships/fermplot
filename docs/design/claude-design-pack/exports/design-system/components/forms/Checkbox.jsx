import React from "react";
(function(){if(typeof document==="undefined"||document.getElementById("fp-check-css"))return;const s=document.createElement("style");s.id="fp-check-css";s.textContent=`
.fp-check{display:inline-flex;align-items:center;gap:8px;font-family:var(--font-sans);font-size:var(--text-body,14px);color:var(--foreground);cursor:pointer;user-select:none}
.fp-check input{position:absolute;opacity:0;width:1px;height:1px}
.fp-check__box{display:inline-flex;align-items:center;justify-content:center;width:16px;height:16px;border:1px solid var(--input);border-radius:var(--radius-sm);background:var(--card);transition:background-color .12s ease,border-color .12s ease;flex:none}
.fp-check__box svg{color:var(--primary-foreground);opacity:0}
.fp-check input:checked + .fp-check__box{background:var(--primary);border-color:var(--primary)}
.fp-check input:checked + .fp-check__box svg{opacity:1}
.fp-check input:focus-visible + .fp-check__box{outline:2px solid var(--ring);outline-offset:2px}
.fp-check input:disabled + .fp-check__box{opacity:.5}
.fp-check--disabled{cursor:not-allowed;color:var(--muted-foreground)}
`;document.head.appendChild(s);})();
export function Checkbox({label,disabled,className="",style,...rest}){
  return <label className={`fp-check${disabled?" fp-check--disabled":""} ${className}`} style={style}>
    <input type="checkbox" disabled={disabled} {...rest} />
    <span className="fp-check__box"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M5 12l5 5l10 -10"></path></svg></span>
    {label?<span>{label}</span>:null}
  </label>;
}
