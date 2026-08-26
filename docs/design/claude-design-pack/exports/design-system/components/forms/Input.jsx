import React from "react";
(function(){if(typeof document==="undefined"||document.getElementById("fp-input-css"))return;const s=document.createElement("style");s.id="fp-input-css";s.textContent=`
.fp-input{font-family:var(--font-sans);font-size:var(--text-body,14px);font-weight:400;color:var(--foreground);background:var(--card);border:1px solid var(--input);border-radius:var(--radius-md);height:32px;padding:0 10px;box-sizing:border-box;transition:border-color .12s ease,box-shadow .12s ease}
.fp-input::placeholder{color:var(--muted-foreground)}
.fp-input:focus{outline:none;border-color:var(--ring);box-shadow:0 0 0 2px color-mix(in srgb,var(--ring) 25%,transparent)}
.fp-input:disabled{opacity:.55;background:var(--muted);cursor:not-allowed}
.fp-input--mono{font-family:var(--font-mono);font-size:var(--text-mono,13px);font-variant-numeric:tabular-nums}
.fp-input--invalid{border-color:var(--error)}
.fp-input--invalid:focus{border-color:var(--error);box-shadow:0 0 0 2px color-mix(in srgb,var(--error) 25%,transparent)}
`;document.head.appendChild(s);})();
export function Input({mono=false,invalid=false,className="",...rest}){
  return <input className={`fp-input${mono?" fp-input--mono":""}${invalid?" fp-input--invalid":""} ${className}`} aria-invalid={invalid||undefined} {...rest} />;
}
