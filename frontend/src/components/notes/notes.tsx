import { IconMessageCircle } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { type ReactNode, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import { getNotes, type Note, type NoteTarget, saveNote } from '@/lib/api/endpoints/notes';
import { isAPIError } from '@/lib/api/errors';
import { problemCode } from '@/lib/api/problem';
import { getApiErrorMessage } from '@/lib/error-utils';
import { formatMeasurementValue } from '@/lib/format-measurement';
import { formatTimestamp } from '@/lib/format-timestamp';
import { textareaClass } from '@/lib/textarea-class';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';
import { useCurrentUser } from '@/providers/auth-provider';
import { emptyDraft, NoteComposer } from './note-composer';
import { NotePinContext } from './note-pins';

function linkedText(text: string) {
  return text.split(/(https?:\/\/[^\s<>"']*[^\s<>"'.,)\]}])/gi).map((part, i) =>
    i % 2 && URL.canParse(part) ? (
      <a key={i} href={part} className="underline" target="_blank" rel="noopener noreferrer">
        {part}
      </a>
    ) : (
      part
    )
  );
}

const labels = { edit: 'Save edit', delete: 'Delete permanently', reply: 'Post reply' };
type Action = Pick<Note, 'id' | 'edited_at'> & { kind: keyof typeof labels; text: string };
type NotesProps = {
  subject: NoteTarget['subject'];
  id: string;
  children?: ReactNode;
  dataRevision?: string;
};

export function Notes(props: NotesProps) {
  const { scopeKey } = useCurrentUser();
  const key = JSON.stringify([scopeKey, props.subject, props.id]);
  return <Discussion key={key} {...props} />;
}

function Discussion({ subject, id, children, dataRevision }: NotesProps) {
  const target = { subject, subject_id: id };
  const { scopeKey, principal } = useCurrentUser();
  const role = principal?.active_workspace?.role;
  const canWrite = permitsWorkspaceWrite(role, 'technician');
  const [draft, setDraft] = useState(emptyDraft);
  const [open, setOpen] = useState(false);
  const [pins, setPins] = useState<string[]>([]);
  const [filter, setFilter] = useState('');
  const [limit, setLimit] = useState(12);
  const [expanded, setExpanded] = useState<string[]>([]);
  const [action, setAction] = useState<Action | null>(null);
  const notes = useQuery({
    queryKey: ['notes', scopeKey, target, dataRevision],
    queryFn: ({ signal }) => getNotes(target, signal),
    enabled: open || target.subject === 'run',
    staleTime: 0,
  });
  const [submitted, setSubmitted] = useState<string>();
  const write = useReceiptCommand({
    invalidate: [['notes', scopeKey]],
    refusal(error) {
      if (!isAPIError(error) || error.status >= 500) return null;
      if (error.status === 404) return { error: 'This note or reading is no longer available.' };
      if (problemCode(error.body) === 'note_changed')
        return {
          conflict: true,
          error: 'Someone edited this note. Review the latest text above before saving again.',
        };
      return { error: getApiErrorMessage(error) };
    },
  });
  const issue = (id?: string) =>
    submitted === id && write.error && <div role="alert">{write.error}</div>;
  async function submit(change: Parameters<typeof saveNote>[1]) {
    const id = 'id' in change ? change.id : (change.parent_id ?? undefined);
    setSubmitted(id);
    const send = (key: string) => saveNote(target, change, key);
    if (!(await write.run(JSON.stringify(change), send, { target: id ?? 'new' }))) return;
    if (id) setAction(null);
    else {
      setFilter('');
      setDraft(emptyDraft);
    }
  }
  const rows = notes.data ?? [];
  const visible = rows.filter((n) => n.text || n.id === action?.id);
  const replies = Map.groupBy(visible, (n) => n.parent_id);
  const threads = rows
    .filter((n) => {
      if (n.parent_id || (pins.length && !pins.includes(n.id))) return false;
      const thread = [n, ...(replies.get(n.id) ?? [])];
      return thread.some(
        (item) => item.id === action?.id || item.text?.toLowerCase().includes(filter.toLowerCase())
      );
    })
    .reverse();
  function show(ids: string[]) {
    setPins(ids);
    setFilter('');
    setLimit(12);
    setExpanded([]);
    if (target.subject === 'run') void notes.refetch();
    setOpen(true);
  }
  function entry(note: Note) {
    const { id, edited_at } = note;
    const manage = canWrite && (role === 'admin' || principal?.id === note.principal_id);
    const active = action?.id === id ? action : null;
    const deleting = active?.kind === 'delete';
    function control(kind: Action['kind'], label: string) {
      const text = kind === 'edit' ? (note.text ?? '') : '';
      return (
        <Button
          size="xs"
          variant="ghost"
          disabled={write.busy}
          onClick={() => setAction({ id, kind, text, edited_at })}
        >
          {label}
        </Button>
      );
    }
    return (
      <div key={note.id} tabIndex={-1} className="min-w-0 space-y-1 text-sm">
        <div className="flex flex-wrap items-center gap-x-2 text-xs text-muted-foreground">
          <strong className="text-foreground">{note.actor_name}</strong>
          <time dateTime={note.created_at}>{formatTimestamp(note.created_at)}</time>
          {note.edited_at && <span title={formatTimestamp(note.edited_at)}>edited</span>}
          {target.subject === 'experiment' && note.run_id && !note.parent_id && (
            <Link
              to="/runs/$id"
              params={{ id: note.run_id }}
              search={{ tab: 'data' }}
              className="underline"
            >
              {note.run_name}
            </Link>
          )}
          {note.time_hours !== null && (
            <span className="font-mono">{formatMeasurementValue(note.time_hours)} h</span>
          )}
          {note.column_name && (
            <span>
              {note.column_name} · row {note.row_index}
              {note.time_hours === null && ' · Reading unavailable'}
            </span>
          )}
        </div>
        <div className="whitespace-pre-wrap break-words">
          {note.text ? linkedText(note.text) : 'Note deleted'}
        </div>
        {active ? (
          <form
            className="grid gap-2"
            onReset={(e) => {
              e.currentTarget.parentElement?.focus();
              setAction(null);
              write.reset();
            }}
            onSubmit={(e) => {
              e.preventDefault();
              const text = active.text.trim();
              if (!deleting && !text) return;
              if (active.kind === 'reply') void submit({ parent_id: id, text });
              else if (active.kind === 'delete') void submit({ id, text: null });
              else {
                const latest = write.conflict && submitted === id;
                void submit({ id, text, edited_at: latest ? edited_at : active.edited_at });
              }
            }}
          >
            {issue(note.id)}
            {!deleting && (
              <textarea
                autoFocus
                className={textareaClass}
                aria-label={active.kind === 'edit' ? 'Edit note' : 'Reply'}
                value={active.text}
                disabled={write.busy}
                onChange={(e) => setAction({ ...active, text: e.target.value })}
                maxLength={4000}
                required
              />
            )}
            <div className="flex gap-2">
              <Button
                size="sm"
                autoFocus={deleting}
                variant={deleting ? 'destructive' : 'default'}
                disabled={write.busy || !note.text}
              >
                {labels[active.kind]}
              </Button>
              <Button type="reset" size="sm" variant="outline">
                Cancel
              </Button>
            </div>
          </form>
        ) : (
          note.text &&
          canWrite && (
            <div className="flex gap-1">
              {!note.parent_id && control('reply', 'Reply')}
              {manage && control('edit', 'Edit')}
              {manage && control('delete', 'Delete')}
            </div>
          )
        )}
      </div>
    );
  }
  return (
    <>
      <Dialog open={open} onOpenChange={(value) => (value ? show([]) : setOpen(false))}>
        <DialogTrigger asChild>
          <Button size="sm" variant="outline">
            <IconMessageCircle />
            Notes{notes.data && ` (${rows.filter((n) => n.text).length})`}
          </Button>
        </DialogTrigger>
        <DialogContent className="max-h-[85dvh] overflow-y-auto">
          <DialogTitle>{target.subject === 'run' ? 'Run' : 'Experiment'} notes</DialogTitle>
          <DialogDescription className="sr-only">Discussion and replies</DialogDescription>
          {pins.length ? (
            <Button size="sm" variant="outline" onClick={() => show([])}>
              All notes
            </Button>
          ) : (
            canWrite && (
              <NoteComposer
                composer={[draft, setDraft]}
                target={target}
                pending={write.busy}
                submit={(note) => void submit(note)}
              />
            )
          )}
          {notes.error && <LoadError error={notes.error} onRetry={() => void notes.refetch()} />}
          {issue()}
          {!pins.length && rows.length > 12 && (
            <Input
              type="search"
              aria-label="Search notes"
              placeholder="Search notes"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            />
          )}
          {threads.slice(0, limit).map((root) => {
            const items = replies.get(root.id) ?? [];
            const hidden = !filter && !expanded.includes(root.id) && items.length > 4;
            const expand = () => setExpanded([...expanded, root.id]);
            return (
              <article key={root.id} className="grid gap-3 border-t pt-3">
                {entry(root)}
                {items.length > 0 && (
                  <div className="ml-3 grid gap-3 border-l pl-3">
                    {hidden && (
                      <Button variant="ghost" size="xs" onClick={expand}>
                        Show earlier replies
                      </Button>
                    )}
                    {items.slice(hidden ? -4 : 0).map(entry)}
                  </div>
                )}
              </article>
            );
          })}
          {threads.length > limit && (
            <Button variant="outline" onClick={() => setLimit(limit + 12)}>
              Show more notes
            </Button>
          )}
          {notes.data && !threads.length && (
            <div className="text-sm text-muted-foreground">
              {pins.length
                ? 'Pinned note no longer available'
                : filter
                  ? 'No matching notes'
                  : 'No notes yet'}
            </div>
          )}
        </DialogContent>
      </Dialog>
      <NotePinContext.Provider value={{ notes: rows, show }}>{children}</NotePinContext.Provider>
    </>
  );
}
