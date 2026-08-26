import React,{useState} from "react";
(function(){if(typeof document==="undefined"||document.getElementById("fp-tabs-css"))return;const s=document.createElement("style");s.id="fp-tabs-css";s.textContent=`
.fp-tabs{display:flex;gap:20px;border-bottom:1px solid var(--border);font-family:var(--font-sans)}
.fp-tab{appearance:none;background:none;border:none;border-bottom:2px solid transparent;margin-bottom:-1px;padding:8px 2px;font-family:inherit;font-size:var(--text-body,14px);font-weight:400;color:var(--muted-foreground);cursor:pointer;transition:color .12s ease}
.fp-tab:hover{color:var(--foreground)}
.fp-tab:focus-visible{outline:2px solid var(--ring);outline-offset:-2px}
.fp-tab--active{color:var(--foreground);font-weight:var(--weight-medium,500);border-bottom-color:var(--primary)}
.fp-tab__count{font-family:var(--font-mono);font-size:var(--text-mono,13px);color:var(--muted-foreground);margin-left:5px;font-variant-numeric:tabular-nums}
`;document.head.appendChild(s);})();
export function Tabs({items=[],value,defaultValue,onValueChange,className="",...rest}){
  const [internal,setInternal]=useState(defaultValue??(items[0]&&items[0].value));
  const active=value!==undefined?value:internal;
  const pick=v=>{if(value===undefined)setInternal(v);if(onValueChange)onValueChange(v);};
  return <div role="tablist" className={`fp-tabs ${className}`} {...rest}>
    {items.map(it=><button key={it.value} role="tab" aria-selected={active===it.value} className={`fp-tab${active===it.value?" fp-tab--active":""}`} onClick={()=>pick(it.value)}>
      {it.label}{it.count!==undefined?<span className="fp-tab__count">{it.count}</span>:null}
    </button>)}
  </div>;
}
