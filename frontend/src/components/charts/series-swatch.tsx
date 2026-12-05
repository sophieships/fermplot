const SHAPE_CLASS = {
  line: 'h-[3px] w-3 rounded-xs',
  bar: 'h-0.5 w-4 rounded-full',
  square: 'size-2 rounded-xs',
  dot: 'size-2 rounded-full',
} as const;

/** A legend mark filled with a series' resolved slot color. */
export function SeriesSwatch({ color, shape }: { color: string; shape: keyof typeof SHAPE_CLASS }) {
  return (
    <span
      aria-hidden="true"
      className={`shrink-0 ${SHAPE_CLASS[shape]}`}
      style={{ backgroundColor: color }}
    />
  );
}
