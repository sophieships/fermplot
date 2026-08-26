import React from "react";
(function(){if(typeof document==="undefined"||document.getElementById("fp-badge-css"))return;const s=document.createElement("style");s.id="fp-badge-css";s.textContent=`
.fp-badge{display:inline-flex;align-items:center;gap:4px;height:20px;padding:0 8px;font-family:var(--font-sans);font-size:var(--text-caption,12px);font-weight:var(--weight-medium,500);line-height:1;border-radius:var(--radius-sm);border:1px solid;white-space:nowrap}
.fp-badge__glyph{font-weight:700;font-family:var(--font-mono)}
`;document.head.appendChild(s);})();
const V={
  draft:{fg:"--status-neutral",bg:"--status-neutral-bg",label:"Draft",dashed:true},
  pending:{fg:"--warning",bg:"--warning-bg",label:"Pending"},
  running:{fg:"--status-running",bg:"--status-running-bg",label:"Running"},
  completed:{fg:"--success",bg:"--success-bg",label:"Completed"},
  failed:{fg:"--error",bg:"--error-bg",label:"Failed"},
  aborted:{fg:"--status-aborted",bg:"--status-aborted-bg",label:"Aborted"},
  archived:{fg:"--status-neutral",bg:"--status-neutral-bg",label:"Archived"},
  good:{fg:"--quality-good",bg:"--quality-good-bg",label:"Good",glyph:"\u2713"},
  suspect:{fg:"--quality-suspect",bg:"--quality-suspect-bg",label:"Suspect",glyph:"!"},
  bad:{fg:"--quality-bad",bg:"--quality-bad-bg",label:"Bad",glyph:"\u2715"},
  info:{fg:"--info",bg:"--info-bg",label:"Info"},
  warn:{fg:"--warning",bg:"--warning-bg",label:"Warning"},
  error:{fg:"--error",bg:"--error-bg",label:"Error"},
  stale:{fg:"--status-neutral",bg:"--status-neutral-bg",label:"Stale",dashed:true},
};
export function Badge({variant="info",children,style,...rest}){
  const v=V[variant]||V.info;
  const st={color:`var(${v.fg})`,background:`var(${v.bg})`,borderColor:`color-mix(in srgb, var(${v.fg}) 40%, transparent)`,borderStyle:v.dashed?"dashed":"solid",...style};
  return <span className="fp-badge" style={st} {...rest}>{v.glyph?<span className="fp-badge__glyph" aria-hidden="true">{v.glyph}</span>:null}{children??v.label}</span>;
}
