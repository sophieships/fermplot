import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import type { MetricMapping } from '@/lib/api/endpoints/metric-mappings';
import { metricMappingsAPI } from '@/lib/api/endpoints/metric-mappings';
import { mappingRefusal } from '../lib/metric-mapping-write';

/** Runs one mapping write at a time and answers the mapping as it now stands. */
export function useMappingCommand() {
  const { run, ...command } = useReceiptCommand<MetricMapping>({
    invalidate: [],
    refusal: mappingRefusal,
  });

  return {
    ...command,
    answer: (mappingId: string, code: string | null) => {
      const choice =
        code === null ? { dismiss: true } : { measurement_type_code: code, confirm: true };
      return run(commandSignature('metric_mapping.update', [mappingId, choice]), (key) =>
        metricMappingsAPI.update(mappingId, choice, key)
      );
    },
    assignMetric: (mappingId: string, measurementTypeCode: string) =>
      run(commandSignature('metric_mapping.update', [mappingId, measurementTypeCode]), (key) =>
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
