import { formatMeasurementValue, NO_VALUE } from './format-measurement';
import { formatCount } from './format-number';
import { formatTimestamp } from './format-timestamp';
import { humanizeCode } from './status';

const ISO_DATETIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/;

export function isFieldRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

/** One line for an untyped JSON value: numbers, timestamps and booleans by type, objects as labelled pairs. */
export function formatFieldValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return NO_VALUE;
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (typeof value === 'number')
    return Number.isInteger(value) ? formatCount(value) : formatMeasurementValue(value);
  if (typeof value === 'string')
    return ISO_DATETIME.test(value) ? formatTimestamp(value, value) : value;
  if (Array.isArray(value)) return value.length ? value.map(formatFieldValue).join(', ') : NO_VALUE;
  if (isFieldRecord(value)) {
    const entries = Object.entries(value);
    return entries.length
      ? entries
          .map(([key, entry]) => `${humanizeCode(key)}: ${formatFieldValue(entry)}`)
          .join(' · ')
      : NO_VALUE;
  }
  return String(value);
}
