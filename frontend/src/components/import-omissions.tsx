import type { RunDataSource } from '@/lib/api/endpoints/data-sources';

export function ImportOmissions({ groups }: { groups: RunDataSource['omissions'] }) {
  if (!groups?.length) return null;
  return (
    <section className="max-w-xl space-y-1 rounded-md border p-3 text-sm whitespace-normal">
      <h4 className="font-medium">Readings left out</h4>
      {groups.map(({ code, sheet, reason, count, items }) => (
        <details key={code}>
          <summary className="cursor-pointer py-1">
            {count} · {sheet && `${sheet} · `}
            {reason}
          </summary>
          <ul className="max-h-56 overflow-auto font-mono text-xs">
            {items.map(({ cell, text, channel, time_text }) => (
              <li className="border-t py-1 whitespace-pre-wrap break-all" key={cell}>
                {cell} · {channel} · “{text}” · Time {time_text || 'missing'}
              </li>
            ))}
          </ul>
        </details>
      ))}
    </section>
  );
}
