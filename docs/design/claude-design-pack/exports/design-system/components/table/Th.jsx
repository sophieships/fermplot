import React from "react";
(function(){if(typeof document==="undefined"||document.getElementById("fp-table-css"))return;const s=document.createElement("style");s.id="fp-table-css";s.textContent=`
.fp-th{font-family:var(--font-sans);font-size:var(--text-caption,12px);font-weight:var(--weight-medium,500);color:var(--muted-foreground);text-align:left;padding:6px 10px;border-bottom:1px solid var(--border);white-space:nowrap}
.fp-th--numeric{text-align:right}
.fp-th__unit{font-family:var(--font-mono);font-weight:400;font-size:var(--text-caption,12px);color:var(--muted-foreground);margin-left:4px}
.fp-td{font-family:var(--font-sans);font-size:var(--text-body,14px);color:var(--foreground);padding:6px 10px;border-bottom:1px solid var(--border);vertical-align:middle}
.fp-td--numeric{text-align:right;font-variant-numeric:tabular-nums}
.fp-td--mono{font-family:var(--font-mono);font-size:var(--text-mono,13px);font-variant-numeric:tabular-nums}
.fp-td--strong{font-weight:var(--weight-medium,500)}
.fp-td--muted{color:var(--muted-foreground)}
`;document.head.appendChild(s);})();
export function Th({unit,numeric=false,className="",children,...rest}){
  return <th className={`fp-th${numeric?" fp-th--numeric":""} ${className}`} {...rest}>{children}{unit?<span className="fp-th__unit">{unit}</span>:null}</th>;
}
