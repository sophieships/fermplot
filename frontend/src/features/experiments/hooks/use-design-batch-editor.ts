import { useState } from 'react';
import type { DesignBatch } from '@/lib/validation/experiment-design.schema';
import type { PreparedBatch } from '../lib/design-drafts';
import type { useStudyCommand } from './use-study-command';

function affectsControl(batch: DesignBatch) {
  if ('assignments' in batch) return batch.assignments.some((item) => item.kind === 'planned');
  if ('factors' in batch) return batch.factors.some((item) => !item.id || 'retire' in item);
  return batch.units.some(
    (item) => 'retire' in item || (item.id ? 'sample_role' in item : item.sample_role === 'control')
  );
}

/** Captures the draft revision and submits a prepared batch without replacing pending work. */
export function useDesignBatchEditor<T, TBody extends DesignBatch>(
  command: ReturnType<typeof useStudyCommand<T, TBody>>,
  setEditing: (editing: boolean) => void
) {
  const [draftEtag, setDraftEtag] = useState('');

  function begin(etag: string) {
    command.reset();
    setDraftEtag(etag);
    setEditing(true);
  }

  async function save(prepared: PreparedBatch<TBody>): Promise<'saved' | 'unchanged' | null> {
    if (!prepared.ok) {
      command.localErrors(prepared.errors);
      return null;
    }
    if (!prepared.body && !command.pending) {
      setEditing(false);
      return 'unchanged';
    }
    const fresh = await command.submit(
      command.pending?.body ?? prepared.body!,
      draftEtag,
      prepared.labels,
      prepared.body && affectsControl(prepared.body) ? prepared.body : undefined
    );
    if (!fresh) return null;
    setEditing(false);
    return 'saved';
  }

  function close() {
    command.close();
    setEditing(false);
  }

  return { begin, save, close };
}
