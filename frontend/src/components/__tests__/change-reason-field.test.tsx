import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { describe, expect, it } from 'vitest';
import {
  type ChangeReason,
  toChangeReasonPayload,
  validateChangeReason,
} from '@/lib/change-reason';
import { ChangeReasonField } from '../change-reason-field';

function ControlledField({
  initialReason = null,
  initialNote = '',
  required = false,
  disabled = false,
  error = null,
}: {
  initialReason?: ChangeReason | null;
  initialNote?: string;
  required?: boolean;
  disabled?: boolean;
  error?: string | null;
}) {
  const [reason, setReason] = useState<ChangeReason | null>(initialReason);
  const [note, setNote] = useState(initialNote);
  return (
    <ChangeReasonField
      reason={reason}
      note={note}
      onReasonChange={setReason}
      onNoteChange={setNote}
      required={required}
      disabled={disabled}
      error={error}
    />
  );
}

describe('ChangeReasonField', () => {
  it('requires a note when Other is selected and prevents clearing when required', async () => {
    const user = userEvent.setup();
    render(<ControlledField required />);

    const other = screen.getByRole('radio', { name: 'Other' });
    await user.click(other);

    expect(other).toHaveAttribute('aria-checked', 'true');
    const noteInput = screen.getByLabelText('Note (required)');
    expect(noteInput).toBeEnabled();
    expect(noteInput).toBeRequired();

    await user.click(other);
    expect(other).toHaveAttribute('aria-checked', 'true');
  });
});

describe('change-reason helpers', () => {
  it('validates optional, required, other-note, orphan-note, and length rules', () => {
    expect(validateChangeReason({ change_reason: null, change_reason_note: '' })).toBeNull();
    expect(
      validateChangeReason({ change_reason: null, change_reason_note: '' }, { required: true })
    ).toBe('Select a change reason.');
    expect(validateChangeReason({ change_reason: null, change_reason_note: 'orphan' })).toBe(
      'Select a change reason before adding a note.'
    );
    expect(validateChangeReason({ change_reason: 'other', change_reason_note: '   ' })).toBe(
      'Enter a note when selecting Other.'
    );
    expect(
      validateChangeReason({ change_reason: 'other', change_reason_note: 'Sensor swapped' })
    ).toBeNull();
    expect(
      validateChangeReason({ change_reason: 'correction', change_reason_note: 'x'.repeat(501) })
    ).toBe('Note must be 500 characters or fewer.');
  });

  it('builds a clean trimmed payload without empty fields', () => {
    expect(toChangeReasonPayload({ change_reason: null, change_reason_note: '' })).toEqual({});
    expect(toChangeReasonPayload({ change_reason: 'cleanup', change_reason_note: '   ' })).toEqual({
      change_reason: 'cleanup',
    });
    expect(
      toChangeReasonPayload({ change_reason: 'other', change_reason_note: '  Manual edit  ' })
    ).toEqual({ change_reason: 'other', change_reason_note: 'Manual edit' });
  });
});
