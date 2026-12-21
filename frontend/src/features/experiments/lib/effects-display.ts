import type { ResponseEffects, WithheldReason } from '@/lib/api/endpoints/study-results';
import { formatMeasurementValue } from '@/lib/format-measurement';
import { humanizeCode } from '@/lib/status';

export const WITHHELD_TEXT: Record<WithheldReason, string> = {
  responses_not_current: 'Fit withheld',
  no_current_values: 'No values yet',
  censored_response: 'Censored response',
  method_not_runnable: 'Method not runnable',
};

export function responseStatus({ outcome, fit, refusal, withheld }: ResponseEffects) {
  if (outcome === 'fitted' && fit) {
    return 'kind' in fit ? 'Exploratory screening' : 'Fitted';
  }
  if (outcome === 'refused' && refusal) return `Refused · ${humanizeCode(refusal.reason)}`;
  if (outcome === 'withheld' && withheld && Object.hasOwn(WITHHELD_TEXT, withheld)) {
    const reason =
      withheld === 'responses_not_current' ? 'Results not current' : WITHHELD_TEXT[withheld];
    return `Withheld · ${reason}`;
  }
  return 'Unavailable';
}

export function formatPValue(value: number): string {
  return value < 0.0001 ? '< 0.0001' : value.toFixed(4);
}

export const percent = (fraction: number) => `${formatMeasurementValue(100 * fraction)}%`;

export function termLabel(factors: readonly string[]) {
  if (factors.length === 2 && factors[0] === factors[1]) return `${factors[0]}²`;
  return factors.length ? factors.join(' × ') : 'Block';
}
