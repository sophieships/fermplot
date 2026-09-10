'use client';

import { humanizeCode } from '@/lib/status';
import { useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { prepareUnits, unitDraft, type UnitDraft } from '../lib/design-drafts';
import { designTextareaClass } from '../lib/design-utils';

export function DesignUnitPaste({
  firstPosition,
  disabled,
  onApply,
}: {
  firstPosition: number;
  disabled: boolean;
  onApply: (rows: UnitDraft[]) => void;
}) {
  const [text, setText] = useState(''),
    [editedPosition, setEditedPosition] = useState<string | null>(null);
  const position = editedPosition ?? String(firstPosition);
  const [preview, setPreview] = useState<UnitDraft[] | null>(null),
    [errors, setErrors] = useState<string[]>([]);
  useEffect(() => setPreview(null), [position]);
  function inspect() {
    const lines = text.replace(/\r\n/g, '\n').trimEnd().split('\n');
    if (!text.trim() || lines.length > 500) {
      setErrors(['Paste between 1 and 500 rows.']);
      setPreview(null);
      return;
    }
    const invalid: string[] = [];
    const rows = lines.map((line, index) => {
      const cells = line.split('\t');
      if (cells.length < 2 || cells.length > 8)
        invalid.push(`Row ${index + 1}: use 2–8 tab-separated columns.`);
      const [
        label = '',
        sampleRole = '',
        designRole = '',
        replicateKind = '',
        block = '',
        group = '',
        placement = '',
        note = '',
      ] = cells;
      return {
        ...unitDraft(undefined, Number(position) + index),
        label: label.trim(),
        sample_role: sampleRole.trim(),
        design_role: designRole.trim() || 'unspecified',
        replicate_kind: replicateKind.trim() || 'unspecified',
        block_label: block.trim(),
        replicate_group: group.trim(),
        placement: placement.trim(),
        note: note.trim(),
      };
    });
    const prepared = prepareUnits(rows);
    if (!prepared.ok) invalid.push(...prepared.errors);
    setErrors(invalid.slice(0, 100));
    setPreview(invalid.length ? null : rows);
  }
  return (
    <details className="rounded-md border p-3">
      <summary className="text-primary cursor-pointer text-sm">Paste planned units</summary>
      <div className="mt-3 space-y-3">
        <p className="text-muted-foreground text-xs">
          One row per unit, tab-separated, without a header. Columns: label, sample role, design
          role, replicate kind, block, replicate group, placement, note. Sample role is required:
          treatment, control, or blank. Empty design role and replicate kind mean unspecified.
          Quoted or multiline cells are not supported.
        </p>
        <div className="space-y-1">
          <Label htmlFor="unit-paste-position">First order position</Label>
          <Input
            id="unit-paste-position"
            type="number"
            min={1}
            max={2147483647}
            value={position}
            disabled={disabled}
            onChange={(event) => {
              setEditedPosition(event.target.value);
              setPreview(null);
            }}
            className="max-w-40 font-mono"
          />
        </div>
        <textarea
          aria-label="Tab-separated planned units"
          className={`${designTextareaClass} font-mono text-xs`}
          maxLength={4 * 1024 * 1024}
          disabled={disabled}
          value={text}
          onChange={(event) => {
            setText(event.target.value);
            setPreview(null);
            setErrors([]);
          }}
        />
        <Button type="button" variant="outline" size="sm" disabled={disabled} onClick={inspect}>
          Preview pasted units
        </Button>
        {errors.length > 0 && (
          <ul role="alert" className="text-error list-disc pl-5 text-sm">
            {errors.map((error, index) => (
              <li key={`${index}:${error}`}>{error}</li>
            ))}
          </ul>
        )}
        {preview && (
          <>
            <div
              className="max-h-64 overflow-auto rounded-md border"
              tabIndex={0}
              role="region"
              aria-label="Pasted unit preview"
            >
              <table className="w-full min-w-[440px] text-left text-sm">
                <caption className="sr-only">Units to add to the unsaved batch</caption>
                <thead>
                  <tr>
                    {['Order', 'Label', 'Sample role', 'Design role', 'Replicate kind'].map(
                      (label) => (
                        <th key={label} className="p-2 font-medium" scope="col">
                          {label}
                        </th>
                      )
                    )}
                  </tr>
                </thead>
                <tbody>
                  {preview.map((row) => (
                    <tr key={row.key} className="border-t">
                      <td className="p-2 font-mono">{row.position}</td>
                      <td className="p-2">{row.label || 'Not labeled'}</td>
                      <td className="p-2">{humanizeCode(row.sample_role)}</td>
                      <td className="p-2">{humanizeCode(row.design_role)}</td>
                      <td className="p-2">{humanizeCode(row.replicate_kind)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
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
              Add {preview.length} previewed units to draft
            </Button>
            <p className="text-muted-foreground text-xs">
              The server changes only when you save the batch.
            </p>
          </>
        )}
      </div>
    </details>
  );
}
