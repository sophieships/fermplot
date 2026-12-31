import { IconMessageCircle } from '@tabler/icons-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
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
import { getNotes, type Note, type NoteTarget, saveNote } from '@/lib/api/endpoints/notes';
import { getApiErrorMessage } from '@/lib/error-utils';
import { formatTimestamp } from '@/lib/format-timestamp';
import { textareaClass } from '@/lib/textarea-class';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';
import { useCurrentUser } from '@/providers/auth-provider';
import { NoteComposer } from './note-composer';
import { NotePinContext } from './note-pins';

function linkedText(text: string) {
  return text.split(/(https?:\/\/[^\s<>"']+)/gi).map((part, i) =>
    i % 2 && URL.canParse(part) ? (
      <a key={i} href={part} className="underline" target="_blank" rel="noopener noreferrer">
        {part}
      </a>
    ) : (
      part
    )
  );
}

type Action = { kind: 'edit' | 'delete' | 'reply'; id: string };

export function Notes({
  subject,
  id,
  children,
}: {
  subject: NoteTarget['subject'];
  id: string;
  children?: ReactNode;
}) {
  const { scopeKey } = useCurrentUser();
  return (
    <Discussion key={JSON.stringify([scopeKey, subject, id])} target={{ subject, subject_id: id }}>
      {children}
    </Discussion>
  );
}

function Discussion({ target, children }: { target: NoteTarget; children?: ReactNode }) {
  const { scopeKey, principal } = useCurrentUser();
  const role = principal?.active_workspace?.role;
  const canWrite = permitsWorkspaceWrite(role, 'technician');
  const client = useQueryClient();
  const [draft, resetDraft] = useState(0);
  const [open, setOpen] = useState(false);
  const [pins, setPins] = useState<string[]>([]);
  const [filter, setFilter] = useState('');
  const [limit, setLimit] = useState(12);
  const [expanded, setExpanded] = useState<string[]>([]);
  const [action, setAction] = useState<Action | null>(null);
  const notes = useQuery({
    queryKey: ['notes', scopeKey, target],
    queryFn: ({ signal }) => getNotes(target, signal),
    enabled: open || target.subject === 'run',
    staleTime: 0,
  });
  const write = useMutation({
    mutationFn: (change: Parameters<typeof saveNote>[1]) => saveNote(target, change),
    onSuccess: async (_, change) => {
      await client.invalidateQueries({ queryKey: ['notes', scopeKey] });
      setAction(null);
      if (!('id' in change) && !change.parent_id) {
        setFilter('');
        resetDraft((value) => value + 1);
      }
    },
  });
  const rows = notes.data ?? [];
  const replies = new Map<string, Note[]>();
  for (const note of rows) {
    if (!note.parent_id || !note.text) continue;
    const thread = replies.get(note.parent_id) ?? [];
    thread.push(note);
    replies.set(note.parent_id, thread);
  }
  const roots = rows.filter((n) => !n.parent_id && (n.text || replies.has(n.id))).reverse();
  const threads = roots.filter(
    (n) =>
      (!pins.length || pins.includes(n.id)) &&
      [n, ...(replies.get(n.id) ?? [])].some((entry) =>
        entry.text?.toLowerCase().includes(filter.toLowerCase())
      )
  );
  function show(ids: string[]) {
    setPins(ids);
    setFilter('');
    setLimit(12);
    setExpanded([]);
    setAction(null);
    write.reset();
    if (target.subject === 'run') void notes.refetch();
    setOpen(true);
  }
  function entry(note: Note) {
    const manage = canWrite && (role === 'admin' || principal?.id === note.principal_id);
    const active = action?.id === note.id ? action.kind : null;
    return (
      <div key={note.id} className="min-w-0 space-y-1 text-sm">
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
          {note.time_hours !== null && <span className="font-mono">{note.time_hours} h</span>}
          {note.column_name && (
            <span>
              {note.column_name} · row {note.row_index}
            </span>
          )}
        </div>
        <div className="whitespace-pre-wrap break-words">
          {note.text ? linkedText(note.text) : 'Note deleted'}
        </div>
        {active ? (
          <form
            className="grid gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              const text = String(new FormData(e.currentTarget).get('text') ?? '').trim();
              if (active !== 'delete' && !text) return;
              write.mutate(
                active === 'reply'
                  ? { parent_id: note.id, text }
                  : { id: note.id, text: active === 'delete' ? null : text }
              );
            }}
          >
            {active !== 'delete' && (
              <textarea
                name="text"
                className={textareaClass}
                aria-label={active === 'edit' ? 'Edit note' : 'Reply'}
                defaultValue={active === 'edit' ? (note.text ?? '') : ''}
                maxLength={4000}
                required
              />
            )}
            <div className="flex gap-2">
              <Button
                size="sm"
                variant={active === 'delete' ? 'destructive' : 'default'}
                disabled={write.isPending}
              >
                {active === 'delete'
                  ? 'Delete permanently'
                  : active === 'edit'
                    ? 'Save edit'
                    : 'Post reply'}
              </Button>
              <Button type="button" size="sm" variant="outline" onClick={() => setAction(null)}>
                Cancel
              </Button>
            </div>
          </form>
        ) : (
          note.text &&
          canWrite && (
            <div className="flex gap-1">
              {!note.parent_id && (
                <Button
                  size="xs"
                  variant="ghost"
                  onClick={() => setAction({ id: note.id, kind: 'reply' })}
                >
                  Reply
                </Button>
              )}
              {manage && (
                <>
                  <Button
                    size="xs"
                    variant="ghost"
                    onClick={() => setAction({ id: note.id, kind: 'edit' })}
                  >
                    Edit
                  </Button>
                  <Button
                    size="xs"
                    variant="ghost"
                    onClick={() => setAction({ id: note.id, kind: 'delete' })}
                  >
                    Delete
                  </Button>
                </>
              )}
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
                key={draft}
                target={target}
                pending={write.isPending}
                submit={write.mutate}
              />
            )
          )}
          {notes.error && <LoadError error={notes.error} onRetry={() => void notes.refetch()} />}
          {write.error && <div role="alert">{getApiErrorMessage(write.error)}</div>}
          {!pins.length && rows.length > 12 && (
            <Input
              type="search"
              aria-label="Search notes"
              placeholder="Search notes"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            />
          )}
          {threads.slice(0, limit).map((root) => (
            <article key={root.id} className="grid gap-3 border-t pt-3">
              {entry(root)}
              {replies.has(root.id) && (
                <div className="ml-3 grid gap-3 border-l pl-3">
                  {!filter &&
                    !expanded.includes(root.id) &&
                    (replies.get(root.id)?.length ?? 0) > 4 && (
                      <Button
                        variant="ghost"
                        size="xs"
                        onClick={() => setExpanded([...expanded, root.id])}
                      >
                        Show earlier replies
                      </Button>
                    )}
                  {replies
                    .get(root.id)
                    ?.slice(filter || expanded.includes(root.id) ? 0 : -4)
                    .map(entry)}
                </div>
              )}
            </article>
          ))}
          {threads.length > limit && (
            <Button variant="outline" onClick={() => setLimit(limit + 12)}>
              Show more notes
            </Button>
          )}
          {notes.data && !threads.length && (
            <div className="text-sm text-muted-foreground">
              {filter ? 'No matching notes' : 'No notes yet'}
            </div>
          )}
        </DialogContent>
      </Dialog>
      <NotePinContext.Provider value={{ notes: rows, show }}>{children}</NotePinContext.Provider>
    </>
  );
}
