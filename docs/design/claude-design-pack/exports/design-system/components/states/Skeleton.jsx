import React from "react";
(function(){if(typeof document==="undefined"||document.getElementById("fp-skeleton-css"))return;const s=document.createElement("style");s.id="fp-skeleton-css";s.textContent=`
.fp-sk{background:var(--muted);border-radius:4px;display:block}
.fp-sk--plot{background:color-mix(in srgb, var(--muted) 62%, transparent)}
.fp-skp{background:var(--card);border:1px solid var(--border);border-radius:var(--radius-lg,8px);padding:10px 12px}
.fp-skp__hd{display:flex;align-items:center;gap:6px;height:24px;margin-bottom:4px}
.fp-skp__ft{margin-top:5px;height:18px;display:flex;align-items:center}
`;document.head.appendChild(s);})();
export function Skeleton({width="100%",height=12,plot,style,...rest}){
  return <span className={`fp-sk${plot?" fp-sk--plot":""}`} style={{width,height,...style}} aria-hidden="true" {...rest}></span>;
}
export function SkeletonPanel({plotHeight=168,style,...rest}){
  return <div className="fp-skp" aria-hidden="true" style={style} {...rest}>
    <div className="fp-skp__hd"><Skeleton width={12} height={3}/><Skeleton width={128} height={12}/><Skeleton width={52} height={10}/></div>
    <Skeleton plot width="100%" height={plotHeight}/>
    <div className="fp-skp__ft"><Skeleton width={196} height={10}/></div>
  </div>;
}
