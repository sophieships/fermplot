import { SERIES_LINE_WIDTH_PX, seriesLineDash } from './metric-panel-option';

/** A series' line as the charts draw it: its colour and its dash. */
export function LineSample({ color, dash }: { color: string; dash?: number }) {
  return (
    <svg width="16" height="6" aria-hidden="true" className="shrink-0">
      <line
        x1="1"
        y1="3"
        x2="15"
        y2="3"
        stroke={color}
        strokeWidth={SERIES_LINE_WIDTH_PX + 0.5}
        strokeLinecap="round"
        strokeDasharray={seriesLineDash(dash)?.join(' ')}
      />
    </svg>
  );
}
