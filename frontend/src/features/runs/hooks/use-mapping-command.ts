'use client';

import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import { metricMappingsAPI } from '@/lib/api/endpoints/metric-mappings';
import type { MetricMapping } from '@/lib/validation/metric-mappings.schema';
import { mappingRefusal } from '../lib/metric-mapping-write';

/** Runs one mapping write at a time and answers the mapping as it now stands. */
export function useMappingCommand() {
  const { run, ...command } = useReceiptCommand<MetricMapping>({
    invalidate: [],
    refusal: mappingRefusal,
  });

  return {
    ...command,
    assignMetric: (mappingId: string, measurementTypeCode: string) =>
      run(
        commandSignature('metric_mapping.update', [mappingId, measurementTypeCode]),
        (key) =>
          metricMappingsAPI.update(mappingId, { measurement_type_code: measurementTypeCode }, key)
      ),
    confirmWithUnit: (mappingId: string, unitId: string) =>
      run(
        commandSignature('metric_mapping.update', [mappingId, { unit_id: unitId, confirm: true }]),
        (key) => metricMappingsAPI.update(mappingId, { unit_id: unitId, confirm: true }, key)
      ),
    confirm: (mappingId: string) =>
      run(commandSignature('metric_mapping.confirm', mappingId), (key) =>
        metricMappingsAPI.confirm(mappingId, key)
      ),
  };
}
