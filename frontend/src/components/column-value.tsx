import { decimalPlaces, NO_VALUE } from '@/lib/format-measurement';

/** A column's number, with blank space where a longer decimal would run, so the points line up. */
export function ColumnValue({ text, places }: { text: string; places: number }) {
  const blank = text === NO_VALUE || text.includes('e') ? 0 : places - decimalPlaces(text);
  if (blank <= 0) return text;
  return (
    <span
      className="after:invisible after:content-[attr(data-blank)]"
      data-blank={`${text.includes('.') ? '' : '.'}${'0'.repeat(blank)}`}
    >
      {text}
    </span>
  );
}
