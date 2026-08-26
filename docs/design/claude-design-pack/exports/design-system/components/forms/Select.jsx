import React from "react";
(function(){if(typeof document==="undefined"||document.getElementById("fp-select-css"))return;const s=document.createElement("style");s.id="fp-select-css";s.textContent=`
.fp-select-wrap{position:relative;display:inline-block}
.fp-select{appearance:none;-webkit-appearance:none;font-family:var(--font-sans);font-size:var(--text-body,14px);color:var(--foreground);background:var(--card);border:1px solid var(--input);border-radius:var(--radius-md);height:32px;padding:0 28px 0 10px;box-sizing:border-box;cursor:pointer;transition:border-color .12s ease,box-shadow .12s ease}
.fp-select:focus{outline:none;border-color:var(--ring);box-shadow:0 0 0 2px color-mix(in srgb,var(--ring) 25%,transparent)}
.fp-select:disabled{opacity:.55;background:var(--muted);cursor:not-allowed}
.fp-select-wrap>svg{position:absolute;right:8px;top:50%;transform:translateY(-50%);pointer-events:none;color:var(--muted-foreground)}
`;document.head.appendChild(s);})();
export function Select({className="",style,children,...rest}){
  return <span className="fp-select-wrap" style={style}><select className={`fp-select ${className}`} {...rest}>{children}</select><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M6 9l6 6l6 -6"></path></svg></span>;
}
