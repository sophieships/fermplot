'use client';

import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import {
  type CurationAction,
  type CurationJobReceipt,
  curationAPI,
} from '@/lib/api/endpoints/curation';
import type {
  DeviationNoteRequest,
  EditValueRequest,
  MeasurementSelectionRequest,
  ReverseActionRequest,
} from '@/lib/validation/curation.schema';
import { CURATION_DENIED, commandRefusal } from '../lib/run-write';

/** Runs one curation write at a time; the caller refetches what the correction changed. */
export function useCurationCommand() {
  const { run, ...command } = useReceiptCommand<CurationAction | CurationJobReceipt>({
    invalidate: [],
    refusal: commandRefusal(CURATION_DENIED),
    // The panel refetches after the slot is free, so a later receipt must not release an
    // uncertain deviation note that a retype would add twice.
    independentAttempts: true,
  });

  return {
    ...command,
    markInvalid: (body: MeasurementSelectionRequest) =>
      run(commandSignature('curation.mark_invalid', body), (key) =>
        curationAPI.markInvalid(body, key)
      ),
    markSuspect: (body: MeasurementSelectionRequest) =>
      run(commandSignature('curation.mark_suspect', body), (key) =>
        curationAPI.markSuspect(body, key)
      ),
    restoreQuality: (body: MeasurementSelectionRequest) =>
      run(commandSignature('curation.restore_quality', body), (key) =>
        curationAPI.restoreQuality(body, key)
      ),
    addDeviationNote: (body: DeviationNoteRequest) =>
      run(commandSignature('curation.deviation_note', body), (key) =>
        curationAPI.addDeviationNote(body, key)
      ),
    editValue: (body: EditValueRequest) =>
      run(commandSignature('curation.edit_value', body), (key) => curationAPI.editValue(body, key)),
    reverseAction: (actionId: string, body: ReverseActionRequest) =>
      run(commandSignature('curation.reverse', [actionId, body]), (key) =>
        curationAPI.reverseAction(actionId, body, key)
      ),
  };
}
