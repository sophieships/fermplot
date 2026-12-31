import { useMutation } from '@tanstack/react-query';
import { LoadError } from '@/components/load-error';
import { TablePagination } from '@/components/table-pagination';
import type { RunDataSource } from '@/lib/api/endpoints/data-sources';
import { formatCount } from '@/lib/format-number';

type Groups = RunDataSource['omissions'];
type Group = NonNullable<Groups>[number];
export type LoadOmissions = (offset: number) => Promise<Groups>;

function Reason({ group, load }: { group: Group; load?: LoadOmissions }) {
  const page = useMutation({
    mutationFn: async (offset: number) => {
      if (!offset) return { offset, items: group.items };
      const groups = await load?.(offset);
      const found = groups?.find(
        (entry) => entry.code === group.code && entry.reason === group.reason
      );
      if (!found || found.count !== group.count)
        throw new Error('The import report changed. Refresh the page.');
      return { offset, items: found.items };
    },
  });
  return (
    <details>
      <summary className="cursor-pointer py-1">
        {formatCount(group.count)} · {group.sheet && `${group.sheet} · `}
        {group.reason}
      </summary>
      {group.common?.map(({ channel, count, text }) => (
        <p key={JSON.stringify([channel, text])}>
          {channel} · {formatCount(count)} cells “{text}”
        </p>
      ))}
      <ul className="max-h-56 overflow-auto font-mono text-xs">
        {(page.data?.items ?? group.items).map(({ cell, text, channel, time_text, note }) => (
          <li className="border-t py-1 whitespace-pre-wrap break-all" key={cell}>
            {cell}
            {note && ` · ${note}`} · {channel} · “{text}” · Time {time_text || 'missing'}
          </li>
        ))}
      </ul>
      {page.isError && <LoadError error={page.error} onRetry={() => page.mutate(page.variables)} />}
      {load && group.items.length > 0 && (
        <TablePagination
          label="Readings left out"
          offset={page.data?.offset ?? 0}
          limit={group.items.length}
          total={group.count}
          onOffsetChange={(start) => page.mutate(start)}
        />
      )}
    </details>
  );
}

export function ImportOmissions({ groups, load }: { groups: Groups; load?: LoadOmissions }) {
  if (!groups?.length) return null;
  return (
    <section className="max-w-xl space-y-1 rounded-md border p-3 text-sm whitespace-normal">
      <h4 className="font-medium">Readings left out</h4>
      {groups.map((group) => (
        <Reason key={JSON.stringify([group.code, group.reason])} group={group} load={load} />
      ))}
    </section>
  );
}
