import type { MethodName } from '@/lib/validation/experiment-responses.schema';

export const METHOD_LABELS: Record<MethodName, string> = {
  'min:v1': 'Minimum',
  'max:v1': 'Maximum',
  'sample_mean:v1': 'Mean of observations',
  'last:v1': 'Last observation',
  'event_value:v1': 'Value at an event',
  'rate:v1': 'Rate',
};
