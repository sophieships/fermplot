import { z } from 'zod';
import type { components } from '@/lib/api/generated/openapi';
import { parseCsv } from '@/lib/parse-csv';
import { DatetimeSchema } from '@/lib/validation/common.schema';

type Schemas = components['schemas'];
export type Train = Schemas['SeedTrain'];
export type Transfer = Schemas['SeedTransfer'];
export type SeedLink = Schemas['SeedLinkRead'];

export function connectedTransfers(links: SeedLink[], runId: string) {
  const connected = new Set<SeedLink>();
  function walk(upstream: boolean) {
    const edges = new Map<string, SeedLink[]>();
    for (const link of links) {
      const from = upstream ? link.run_id : link.source_run_id;
      if (!from) continue;
      const group = edges.get(from) ?? [];
      group.push(link);
      edges.set(from, group);
    }
    const pending = new Set([runId]);
    for (const id of pending) {
      for (const link of edges.get(id) ?? []) {
        connected.add(link);
        const next = upstream ? link.source_run_id : link.run_id;
        if (next) pending.add(next);
      }
    }
  }
  walk(true);
  walk(false);
  return links.filter((link) => connected.has(link));
}

const transferTime = DatetimeSchema.or(z.iso.datetime({ precision: -1, offset: true }));

export function pastedTransfers(text: string, runs: Train['runs']): Transfer[] | string {
  const lines = parseCsv(text.replace(/[\r\n]+$/, ''), '\t');
  if (typeof lines === 'string') return lines;
  if (!lines.length) return 'Paste a source and recipient.';
  if (lines.length > 200) return 'Paste up to 200 rows at once.';
  const add: Transfer[] = [];
  for (const [index, line] of lines.entries()) {
    const [source, recipient, volume, time, ...extra] = line.map((cell) => cell.trim());
    const row = 'Row ' + (index + 1);
    if (!source || !recipient || extra.length)
      return row + ' needs a source and recipient, then optional mL and time.';
    const resolve = (value: string) =>
      runs.filter(
        (run) =>
          run.name === value ||
          run.id === value ||
          (value.length >= 8 && run.id.startsWith(value.toLowerCase()))
      );
    const from = resolve(source);
    const to = resolve(recipient);
    if (from.length !== 1 || to.length !== 1)
      return row + ' needs unique run names or IDs. Check both runs.';
    if (volume && /^[1-9]\d{0,2}[.,]\d{3}$/.test(volume))
      return (
        row +
        ' has an ambiguous volume. The separator could mark decimals or thousands. Write 1500 or 1.5, for example.'
      );
    const decimal = volume?.replace(',', '.');
    if (
      volume &&
      (!/^(?:\d+\.?\d*|\.\d+)$/.test(decimal) ||
        !Number.isFinite(Number(decimal)) ||
        Number(decimal) <= 0)
    )
      return row + ' needs a positive volume in mL.';
    if (time && !transferTime.safeParse(time).success)
      return row + ' needs a timestamp with a time zone, such as 2026-12-10T15:30Z.';
    add.push({
      source_run_id: from[0].id,
      run_id: to[0].id,
      volume_ml: volume ? Number(decimal) : null,
      transferred_at: time || null,
    });
  }
  return add;
}
