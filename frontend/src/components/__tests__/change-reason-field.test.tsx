import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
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
  it('renders all six reasons in an accessible radiogroup and disables the note until selected', () => {
    render(<ControlledField />);

    const group = screen.getByRole('radiogroup', { name: 'Change reason' });
    expect(group).toBeInTheDocument();
    for (const label of [
      'Correction',
      'Recalibration',
      'Data curation',
      'Protocol update',
      'Cleanup',
      'Other',
    ]) {
      expect(screen.getByRole('radio', { name: label })).toHaveAttribute('aria-checked', 'false');
    }

    const noteInput = screen.getByLabelText('Note (optional)');
    expect(noteInput).toBeDisabled();
    expect(noteInput).not.toBeRequired();
    expect(noteInput).toHaveAttribute('maxlength', '500');
  });

  it('selects a reason in one tap, enables the note, and clears both when deselected in optional mode', async () => {
    const user = userEvent.setup();
    render(<ControlledField />);

    const correction = screen.getByRole('radio', { name: 'Correction' });
    await user.click(correction);

    expect(correction).toHaveAttribute('aria-checked', 'true');
    const noteInput = screen.getByLabelText('Note (optional)');
    expect(noteInput).toBeEnabled();
    await user.type(noteInput, 'Fixed inoculation time');
    expect(noteInput).toHaveValue('Fixed inoculation time');

    await user.click(correction);
    expect(correction).toHaveAttribute('aria-checked', 'false');
    expect(noteInput).toBeDisabled();
    expect(noteInput).toHaveValue('');
  });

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

  it('renders validation errors and respects disabled state', () => {
    const onReasonChange = vi.fn();
    render(
      <ChangeReasonField
        reason="other"
        note=""
        onReasonChange={onReasonChange}
        onNoteChange={vi.fn()}
        disabled
        error="Enter a note when selecting Other."
      />
    );

    expect(screen.getByRole('alert')).toHaveTextContent('Enter a note when selecting Other.');
    expect(screen.getByRole('radio', { name: 'Other' })).toBeDisabled();
    expect(screen.getByLabelText('Note (required)')).toBeDisabled();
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
