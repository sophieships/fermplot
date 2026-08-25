import type { SVGProps } from 'react';

/**
 * The fermPlot mark: a stirred bioreactor whose impeller and sampled data
 * points share one accent colour.
 *
 * Inline rather than an <img> so it follows the theme: the vessel takes
 * `currentColor`, the accent takes `--brand`, the single token the palette
 * decision sets (see globals.css). Recolouring the brand never means
 * redrawing the mark. Static copies for favicons and external use live in
 * public/brand/.
 */
export function FermplotMark({ title, ...props }: SVGProps<SVGSVGElement> & { title?: string }) {
  return (
    <svg
      viewBox="0 0 64 64"
      fill="none"
      role={title ? 'img' : undefined}
      aria-hidden={title ? undefined : true}
      {...props}
    >
      {title ? <title>{title}</title> : null}
      <rect x="8" y="16" width="22" height="36" rx="7" stroke="currentColor" strokeWidth="4" />
      <rect x="15.5" y="5" width="7" height="5" rx="2" fill="currentColor" />
      <line x1="19" y1="10" x2="19" y2="34" stroke="currentColor" strokeWidth="2.6" />
      <line
        x1="13.5"
        y1="34"
        x2="24.5"
        y2="34"
        stroke="var(--brand)"
        strokeWidth="3.2"
        strokeLinecap="round"
      />
      <g stroke="currentColor" strokeWidth="2.4" opacity="0.45">
        <line x1="32" y1="26" x2="46" y2="16" />
        <line x1="32" y1="33" x2="48" y2="33" />
        <line x1="32" y1="40" x2="46" y2="50" />
      </g>
      <g fill="var(--brand)">
        <circle cx="51" cy="15" r="5.2" />
        <circle cx="53" cy="33" r="5.2" />
        <circle cx="51" cy="51" r="5.2" />
      </g>
    </svg>
  );
}
