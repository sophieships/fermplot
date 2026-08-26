import React from "react";
(function(){if(typeof document==="undefined"||document.getElementById("fp-tip-css"))return;const s=document.createElement("style");s.id="fp-tip-css";s.textContent=`
.fp-tip{position:relative;display:inline-flex}
.fp-tip__bubble{position:absolute;z-index:50;background:var(--popover);color:var(--popover-foreground);border:1px solid var(--border);border-radius:var(--radius-sm);font-family:var(--font-sans);font-size:var(--text-caption,12px);font-weight:400;line-height:1.4;padding:4px 8px;white-space:nowrap;box-shadow:0 1px 3px color-mix(in srgb,var(--foreground) 12%,transparent);opacity:0;pointer-events:none;transition:opacity .12s ease}
.fp-tip:hover .fp-tip__bubble,.fp-tip:focus-within .fp-tip__bubble,.fp-tip--open .fp-tip__bubble{opacity:1}
.fp-tip--top .fp-tip__bubble{bottom:calc(100% + 6px);left:50%;transform:translateX(-50%)}
.fp-tip--bottom .fp-tip__bubble{top:calc(100% + 6px);left:50%;transform:translateX(-50%)}
.fp-tip--left .fp-tip__bubble{right:calc(100% + 6px);top:50%;transform:translateY(-50%)}
.fp-tip--right .fp-tip__bubble{left:calc(100% + 6px);top:50%;transform:translateY(-50%)}
.fp-tip__mono{font-family:var(--font-mono);font-variant-numeric:tabular-nums}
`;document.head.appendChild(s);})();
export function Tooltip({label,side="top",open=false,children,className="",...rest}){
  return <span className={`fp-tip fp-tip--${side}${open?" fp-tip--open":""} ${className}`} {...rest}>
    {children}
    <span role="tooltip" className="fp-tip__bubble">{label}</span>
  </span>;
}
