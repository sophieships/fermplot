'use client';

import { type ReactNode, useEffect, useEffectEvent, useRef } from 'react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import type { useStudyCommand } from '../hooks/use-study-command';
import { DESIGN_PAGE_SIZE } from '../lib/design-utils';

export function DesignLoadError({
  retry,
  subject = 'design',
}: {
  retry: () => void;
  subject?: 'design' | 'responses';
}) {
  return (
    <Alert variant="error">
      <AlertDescription>
        Could not load this {subject} page.{' '}
        <Button variant="outline" size="sm" onClick={retry}>
          Retry
        </Button>
      </AlertDescription>
    </Alert>
  );
}
export function DesignUnavailable({ onDenied }: { onDenied?: () => void }) {
  const notify = useEffectEvent(() => onDenied?.());
  const notified = useRef(false);
  useEffect(() => {
    if (notified.current) return;
    notified.current = true;
    notify();
  }, []);

  return (
    <Alert variant="error">
      <AlertDescription>
        This experiment design is unavailable. Reload the experiment to check your current workspace
        access.
      </AlertDescription>
    </Alert>
  );
}
export function DesignPageNav({
  offset,
  total,
  disabled,
  label,
  onChange,
}: {
  offset: number;
  total: number;
  disabled: boolean;
  label: string;
  onChange: (offset: number) => void;
}) {
  if (total <= DESIGN_PAGE_SIZE && offset === 0) return null;
  return (
    <nav aria-label={label} className="flex flex-wrap items-center gap-3">
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={disabled || offset === 0}
        onClick={() => onChange(offset - DESIGN_PAGE_SIZE)}
      >
        Previous
      </Button>
      <span className="text-muted-foreground text-xs">
        Page {offset / DESIGN_PAGE_SIZE + 1} of {Math.max(1, Math.ceil(total / DESIGN_PAGE_SIZE))}
      </span>
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={disabled || offset + DESIGN_PAGE_SIZE >= total}
        onClick={() => onChange(offset + DESIGN_PAGE_SIZE)}
      >
        Next
      </Button>
    </nav>
  );
}
export function DesignCommandFeedback<T, TBody extends object>({
  command,
  children,
  canAccept = true,
  subject = 'design',
}: {
  command: ReturnType<typeof useStudyCommand<T, TBody>>;
  children?: ReactNode;
  canAccept?: boolean;
  subject?: 'design' | 'assignments' | 'responses';
}) {
  const canAcceptRevision = canAccept && command.canAcceptLatest;
  return (
    <>
      {command.error && (
        <Alert variant="error">
          <AlertDescription>
            <p>{command.error}</p>
            {command.diagnostics.length > 0 && (
              <ul className="mt-2 list-disc space-y-1 pl-5">
                {command.diagnostics.map((message, index) => (
                  <li key={`${index}:${message}`}>{message}</li>
                ))}
              </ul>
            )}
          </AlertDescription>
        </Alert>
      )}
      {command.conflict && (
        <section
          aria-label={`Review latest ${subject}`}
          className="bg-muted space-y-3 rounded-md border p-4"
        >
          <Button
            type="button"
            variant="outline"
            disabled={command.busy}
            onClick={() => void command.loadLatest()}
          >
            Load latest {subject}
          </Button>
          {command.latest && (
            <>
              <h3 className="text-sm font-medium">Latest saved {subject}</h3>
              {children}
              <Button
                type="button"
                variant="outline"
                disabled={command.busy || !canAcceptRevision}
                onClick={command.acceptLatest}
              >
                Use reviewed revision for my changes
              </Button>
              {!canAcceptRevision && (
                <p className="text-sm">These changes cannot be applied to the latest experiment.</p>
              )}
            </>
          )}
        </section>
      )}
      {command.saved && (
        <p role="status" className="text-success text-sm">
          {subject === 'design'
            ? 'Design changes saved.'
            : subject === 'responses'
              ? 'Response changes saved.'
              : 'Run assignments saved.'}
        </p>
      )}
    </>
  );
}
export function DesignSaveActions({
  busy,
  pending,
  conflict,
  onCancel,
}: {
  busy: boolean;
  pending: boolean;
  conflict: boolean;
  onCancel: () => void;
}) {
  return (
    <div className="flex flex-wrap justify-end gap-2 border-t pt-4">
      <Button type="button" variant="outline" onClick={onCancel}>
        {pending ? 'Close and recover later' : 'Cancel'}
      </Button>
      <Button type="submit" disabled={busy || conflict}>
        {busy ? 'Saving…' : pending ? 'Retry saved batch' : 'Save changes'}
      </Button>
    </div>
  );
}
