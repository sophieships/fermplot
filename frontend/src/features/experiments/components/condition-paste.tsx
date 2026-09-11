'use client';

import { useState } from 'react';
import { Button } from '@/components/ui/button';
import type { ConditionKind } from '@/lib/validation/experiment-design.schema';
import { prepareConditions, type ConditionDraft } from '../lib/design-drafts';
import { designTextareaClass } from '../lib/design-utils';

export function ConditionPaste({
  unitId,
  drafts,
  kind,
  disabled,
  onApply,
}: {
  unitId: string;
  drafts: ConditionDraft[];
  kind: ConditionKind;
  disabled: boolean;
  onApply: (drafts: ConditionDraft[]) => void;
}) {
  const [text, setText] = useState(''),
    [preview, setPreview] = useState<ConditionDraft[] | null>(null),
    [errors, setErrors] = useState<string[]>([]);
  function inspect() {
    const rows = text.trimEnd().split(/\r?\n/),
      failures: string[] = [],
      seen = new Set<string>();
    if (!text.trim() || rows.length > drafts.length) {
      setErrors(['Paste one row per visible factor, within the current page.']);
      return;
    }
    const next = drafts.map((draft) => ({ ...draft }));
    rows.forEach((row, index) => {
      const [name, value = '', provenance = '', reason = '', ...extra] = row.split('\t');
      const match = next.find((draft) => draft.factor.name === name?.trim());
      if (!match || seen.has(name.trim()) || extra.length) {
        failures.push(
          `Row ${index + 1}: use a distinct visible factor name and no more than four columns.`
        );
        return;
      }
      seen.add(name.trim());
      match.value = value.trim();
      match.provenance = provenance.trim();
      match.reason = reason.trim();
    });
    const prepared = prepareConditions(unitId, kind, next);
    if (!prepared.ok) failures.push(...prepared.errors);
    setErrors(failures);
    setPreview(failures.length ? null : next);
  }
  return (
    <details className="rounded-md border p-3">
      <summary className="text-primary cursor-pointer text-sm">
        Paste {kind} conditions for this unit
      </summary>
      <div className="mt-3 space-y-3">
        <p className="text-muted-foreground text-xs">
          Tab-separated columns without a header: exact visible factor name, value, provenance,
          correction reason. Leave provenance and reason empty for planned values. An empty value
          clears an existing assignment; missing factors keep their draft values.
        </p>
        <textarea
          aria-label={`Tab-separated ${kind} conditions`}
          className={designTextareaClass}
          value={text}
          disabled={disabled}
          maxLength={4 * 1024 * 1024}
          onChange={(event) => {
            setText(event.target.value);
            setPreview(null);
            setErrors([]);
          }}
        />
        <Button type="button" size="sm" variant="outline" disabled={disabled} onClick={inspect}>
          Preview pasted conditions
        </Button>
        {errors.length > 0 && (
          <ul role="alert" className="text-error list-disc pl-5 text-sm">
            {errors.map((message, index) => (
              <li key={index}>{message}</li>
            ))}
          </ul>
        )}
        {preview && (
          <>
            <ul className="space-y-1 text-sm">
              {preview.map((draft) => (
                <li key={draft.factor.id}>
                  {draft.factor.name}:{' '}
                  <span className="font-mono">
                    {draft.value || (draft.original ? 'Clear assignment' : 'Missing')}
                  </span>
                  {kind === 'recorded' && draft.value && <> · Provenance: {draft.provenance}</>}
                  {draft.reason && <> · Reason: {draft.reason}</>}
                </li>
              ))}
            </ul>
            <Button
              type="button"
              size="sm"
              disabled={disabled}
              onClick={() => {
                onApply(preview);
                setPreview(null);
                setText('');
              }}
            >
              Apply preview to draft
            </Button>
          </>
        )}
      </div>
    </details>
  );
}
