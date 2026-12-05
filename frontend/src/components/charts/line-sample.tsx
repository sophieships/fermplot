import { SERIES_LINE_WIDTH_PX, seriesLineDash } from './metric-panel-option';

export function LineSample({
  color,
  dash,
  strokeWidth = SERIES_LINE_WIDTH_PX + 0.5,
}: {
  color: string;
  dash?: number;
  strokeWidth?: number;
}) {
  return (
    <svg width="16" height="6" aria-hidden="true" className="shrink-0">
      <line
        x1="1"
        y1="3"
        x2="15"
        y2="3"
        stroke={color}
        strokeWidth={strokeWidth}
        strokeLinecap="round"
        strokeDasharray={seriesLineDash(dash)?.join(' ')}
      />
    </svg>
  );
}
