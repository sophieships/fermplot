import React from "react";
(function(){if(typeof document==="undefined"||document.getElementById("fp-btn-css"))return;const s=document.createElement("style");s.id="fp-btn-css";s.textContent=`
.fp-btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;font-family:var(--font-sans);font-weight:var(--weight-medium,500);border:1px solid transparent;border-radius:var(--radius-md);cursor:pointer;white-space:nowrap;transition:background-color .12s ease,border-color .12s ease,color .12s ease}
.fp-btn:focus-visible{outline:2px solid var(--ring);outline-offset:2px}
.fp-btn:disabled{opacity:.5;cursor:not-allowed}
.fp-btn--sm{height:28px;padding:0 10px;font-size:var(--text-caption,12px)}
.fp-btn--md{height:32px;padding:0 12px;font-size:var(--text-body,14px)}
.fp-btn--lg{height:36px;padding:0 14px;font-size:var(--text-body,14px)}
.fp-btn--primary{background:var(--primary);color:var(--primary-foreground)}
.fp-btn--primary:hover:not(:disabled){background:color-mix(in srgb,var(--primary) 86%,var(--foreground))}
.fp-btn--primary:active:not(:disabled){background:color-mix(in srgb,var(--primary) 78%,var(--foreground))}
.fp-btn--secondary{background:var(--secondary);color:var(--secondary-foreground);border-color:var(--border)}
.fp-btn--secondary:hover:not(:disabled){background:color-mix(in srgb,var(--secondary) 90%,var(--foreground))}
.fp-btn--secondary:active:not(:disabled){background:color-mix(in srgb,var(--secondary) 84%,var(--foreground))}
.fp-btn--ghost{background:transparent;color:var(--foreground)}
.fp-btn--ghost:hover:not(:disabled){background:var(--accent);color:var(--accent-foreground)}
.fp-btn--destructive{background:var(--destructive);color:var(--destructive-foreground)}
.fp-btn--destructive:hover:not(:disabled){background:color-mix(in srgb,var(--destructive) 86%,var(--foreground))}
.fp-btn--cta{background:var(--cta);color:var(--cta-foreground)}
.fp-btn--cta:hover:not(:disabled){background:color-mix(in srgb,var(--cta) 88%,var(--foreground))}
`;document.head.appendChild(s);})();
export function Button({variant="primary",size="md",className="",children,...rest}){
  return <button className={`fp-btn fp-btn--${variant} fp-btn--${size} ${className}`} {...rest}>{children}</button>;
}
