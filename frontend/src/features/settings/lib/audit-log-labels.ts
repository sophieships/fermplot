import type { AuditAction, AuditTargetType } from '@/lib/api/endpoints/workspace-audit-logs';
import { humanizeCode } from '@/lib/status';

const AUDIT_ACTION_LABELS = {
  create: 'Create',
  update: 'Update',
  delete: 'Delete',
  review: 'Review',
  upload: 'Upload',
  ingest: 'Ingest',
  verify: 'Verify',
  refuse: 'Refuse',
  export: 'Export',
} satisfies Record<AuditAction, string>;

export const AUDIT_ACTIONS: readonly AuditAction[] = [
  'create',
  'update',
  'delete',
  'review',
  'upload',
  'ingest',
  'verify',
  'refuse',
  'export',
];

const AUDIT_TARGET_TYPE_KEYS = {
  access_request: true,
  artifact: true,
  artifact_request: true,
  assay_result: true,
  board: true,
  curation_action: true,
  data_source: true,
  delegated_credential: true,
  experiment: true,
  ingestion_job: true,
  measurement: true,
  metric: true,
  metric_quality_rules: true,
  metric_mapping: true,
  organism: true,
  pilot_catalogue_plan: true,
  process_phase: true,
  reference_set: true,
  report_publication: true,
  response_job: true,
  retained_storage: true,
  run: true,
  run_event: true,
  run_gas_source: true,
  run_volume_source: true,
  run_solution: true,
  run_solution_addition: true,
  run_template: true,
  run_calibration: true,
  sample: true,
  scientific_rate_unit: true,
  source_profile: true,
  species: true,
  system_command: true,
  system_setting: true,
  unit: true,
  upload: true,
  user: true,
  vessel: true,
  workspace: true,
} satisfies Record<AuditTargetType, true>;

export const AUDIT_TARGET_TYPES: readonly AuditTargetType[] = (
  Object.keys(AUDIT_TARGET_TYPE_KEYS) as AuditTargetType[]
).sort((left, right) => formatAuditTargetType(left).localeCompare(formatAuditTargetType(right)));

type AuditActionTone = 'neutral' | 'success' | 'caution' | 'blocked';

const AUDIT_ACTION_TONES = {
  create: 'success',
  update: 'caution',
  delete: 'blocked',
  review: 'caution',
  upload: 'neutral',
  ingest: 'neutral',
  verify: 'success',
  refuse: 'blocked',
  export: 'neutral',
} satisfies Record<AuditAction, AuditActionTone>;

export function formatAuditAction(action: string): string {
  if (Object.hasOwn(AUDIT_ACTION_LABELS, action)) {
    return AUDIT_ACTION_LABELS[action as AuditAction];
  }
  return humanizeCode(action) || 'Unknown action';
}

export function auditActionTone(action: string): AuditActionTone {
  if (Object.hasOwn(AUDIT_ACTION_TONES, action)) {
    return AUDIT_ACTION_TONES[action as AuditAction];
  }
  return 'neutral';
}

export function formatAuditTargetType(targetType: string): string {
  return humanizeCode(targetType) || 'Unknown target';
}

export function formatJsonSnapshot(value: Record<string, unknown> | null): string | null {
  if (value === null) return null;
  return JSON.stringify(value, null, 2);
}
