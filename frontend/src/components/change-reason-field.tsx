import { useId } from 'react';
import { Button } from '@/components/ui/button';
import { Label } from '@/components/ui/label';
import {
  CHANGE_REASON_NOTE_MAX_LENGTH,
  CHANGE_REASONS,
  type ChangeReason,
  formatChangeReason,
} from '@/lib/change-reason';
import { textareaClass } from '@/lib/textarea-class';
import { cn } from '@/lib/utils';

export interface ChangeReasonFieldProps {
  reason: ChangeReason | null;
  note: string;
  onReasonChange: (reason: ChangeReason | null) => void;
  onNoteChange: (note: string) => void;
  required?: boolean;
  disabled?: boolean;
  label?: string;
  error?: string | null;
  idPrefix?: string;
  className?: string;
}

/** One-tap change-reason selector paired with an optional note (required for ``other``). */
export function ChangeReasonField({
  reason,
  note,
  onReasonChange,
  onNoteChange,
  required = false,
  disabled = false,
  label = 'Change reason',
  error = null,
  idPrefix,
  className,
}: ChangeReasonFieldProps): React.ReactElement {
  const generatedId = useId();
  const prefix = idPrefix ?? generatedId;
  const legendId = `${prefix}-legend`;
  const noteId = `${prefix}-note`;
  const errorId = `${prefix}-error`;
  const noteRequired = reason === 'other';

  function selectReason(candidate: ChangeReason) {
    if (reason === candidate) {
      if (!required) {
        onReasonChange(null);
        if (note.length > 0) onNoteChange('');
      }
      return;
    }
    onReasonChange(candidate);
  }

  return (
    <fieldset
      disabled={disabled}
      className={cn('space-y-3', className)}
      aria-invalid={Boolean(error) || undefined}
      aria-describedby={error ? errorId : undefined}
    >
      <legend id={legendId} className="text-sm leading-none font-medium">
        {label}
        {required && (
          <span className="text-destructive ml-0.5" aria-hidden="true">
            *
          </span>
        )}
      </legend>

      <div
        role="radiogroup"
        aria-labelledby={legendId}
        aria-required={required || undefined}
        className="flex flex-wrap gap-1.5"
      >
        {CHANGE_REASONS.map((option) => {
          const selected = reason === option;
          return (
            <Button
              key={option}
              type="button"
              role="radio"
              size="sm"
              variant={selected ? 'secondary' : 'outline'}
              aria-checked={selected}
              disabled={disabled}
              onClick={() => selectReason(option)}
            >
              {formatChangeReason(option)}
            </Button>
          );
        })}
      </div>

      <div className="space-y-1">
        <Label htmlFor={noteId}>{noteRequired ? 'Note (required)' : 'Note (optional)'}</Label>
        <textarea
          id={noteId}
          rows={2}
          maxLength={CHANGE_REASON_NOTE_MAX_LENGTH}
          required={noteRequired}
          disabled={disabled || reason === null}
          aria-invalid={Boolean(error) || undefined}
          aria-describedby={error ? errorId : undefined}
          className={cn(textareaClass, 'min-h-16')}
          value={note}
          onChange={(event) => onNoteChange(event.target.value)}
        />
      </div>

      {error && (
        <p id={errorId} role="alert" className="text-destructive text-xs">
          {error}
        </p>
      )}
    </fieldset>
  );
}
