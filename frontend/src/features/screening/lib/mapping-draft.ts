import {
  ASSAY_REQUIRED_COLUMNS,
  ASSAY_RESERVED_COLUMNS,
  CULTURE_REQUIRED_COLUMNS,
  CULTURE_RESERVED_COLUMNS,
  type PlateFormat,
  type ScreeningMapping,
  ScreeningMappingSchema,
  type ScreeningMode,
} from '@/lib/validation/screening.schema';
import type { Quality } from '@/lib/validation/common.schema';

export interface ColumnDraft {
  column: string;
  metricId: string;
  unitId: string;
}

export interface MappingDraft {
  mode: ScreeningMode | '';
  plateFormat: PlateFormat | '';
  timezone: string;
  method: string;
  quality: Quality;
  columns: ColumnDraft[];
}

export const EMPTY_MAPPING_DRAFT: MappingDraft = {
  mode: '',
  plateFormat: '',
  timezone: '',
  method: '',
  quality: 'good',
  columns: [],
};

export function reservedColumns(mode: ScreeningMode): readonly string[] {
  return mode === 'culture_endpoint:v1' ? CULTURE_RESERVED_COLUMNS : ASSAY_RESERVED_COLUMNS;
}

export function requiredColumns(mode: ScreeningMode): readonly string[] {
  return mode === 'culture_endpoint:v1' ? CULTURE_REQUIRED_COLUMNS : ASSAY_REQUIRED_COLUMNS;
}

export type MappingDraftResult =
  | { ok: true; mapping: ScreeningMapping }
  | { ok: false; message: string };

/**
 * Turn the reviewed draft into the mapping the server digests. The column text is sent as the
 * file spells it, minus the byte-order mark and outer whitespace: the server case-folds both
 * the mapping and the header, so the two always name the same column.
 */
export function buildMapping(draft: MappingDraft): MappingDraftResult {
  if (draft.mode === '') return { ok: false, message: 'Choose which mode this file declares.' };
  if (draft.plateFormat === '')
    return { ok: false, message: 'Choose the plate format this file uses.' };
  const mapped = draft.columns.filter((column) => column.metricId !== '');
  if (mapped.length === 0)
    return { ok: false, message: 'Map at least one column to a metric.' };
  const parsed = ScreeningMappingSchema.safeParse({
    mode: draft.mode,
    plate_format: draft.plateFormat,
    timezone: draft.timezone.trim() || null,
    method: draft.method.trim() || null,
    quality: draft.quality,
    columns: mapped.map((column) => ({
      column: column.column,
      measurement_type_id: column.metricId,
      unit_id: column.unitId || null,
    })),
  });
  if (!parsed.success) return { ok: false, message: parsed.error.issues[0].message };
  return { ok: true, mapping: parsed.data };
}
