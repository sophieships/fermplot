import React,{useState} from "react";
(function(){if(typeof document==="undefined"||document.getElementById("fp-segmented-css"))return;const s=document.createElement("style");s.id="fp-segmented-css";s.textContent=`
.fp-seg{display:inline-flex;border:1px solid var(--border);border-radius:var(--radius-md,6px);background:var(--card);padding:2px;gap:2px}
.fp-seg__b{height:24px;padding:0 8px;border:none;border-radius:var(--radius-sm,4px);background:transparent;font-family:var(--font-sans);font-size:var(--text-caption,12px);font-weight:var(--weight-medium,500);color:var(--muted-foreground);cursor:pointer;display:inline-flex;align-items:center;gap:5px;transition:background-color .12s ease,color .12s ease}
.fp-seg__b:hover{color:var(--foreground)}
.fp-seg__b[aria-pressed="true"]{background:var(--accent);color:var(--accent-foreground)}
.fp-seg__b:focus-visible{outline:2px solid var(--ring);outline-offset:2px}
`;document.head.appendChild(s);})();
export function Segmented({items=[],value,defaultValue,onValueChange,label,style,...rest}){
  const [internal,setInternal]=useState(defaultValue??(items[0]&&items[0].value));
  const active=value!==undefined?value:internal;
  const pick=v=>{if(value===undefined)setInternal(v);if(onValueChange)onValueChange(v);};
  return <div className="fp-seg" role="group" aria-label={label} style={style} {...rest}>
    {items.map(it=><button key={it.value} type="button" className="fp-seg__b" aria-pressed={active===it.value} onClick={()=>pick(it.value)}>{it.icon||null}{it.label}</button>)}
  </div>;
}
