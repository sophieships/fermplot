import type { ReviewFile } from '@/features/upload';
import type { SourceFileInspection } from '@/lib/api/endpoints/source-files';
import { fileStem } from './batch-rows';
import type { DropItem } from './drop';
import type { Reading } from './drop-reading';

export function proposalsFor(
  items: DropItem[],
  readings: Map<ReviewFile, Reading>,
  terms: string[]
) {
  const reactor = new RegExp('^(?:' + terms.join('|') + ')[ _-]?(?:no\\.?[ _-]?)?\\d+[a-z]?$', 'i');
  const byName = new Map<string, Set<string>>();
  const counts = new Map<string, number>();
  const proposals = items.map((item) => {
    const read = 'file' in item ? readings.get(item.file) : undefined;
    const proposal = identify(item, read?.inspection, reactor);
    if (!read || read.error || read.duplicate || read.splitId || !proposal.name) return proposal;
    const keys = byName.get(proposal.name) ?? new Set<string>();
    keys.add(proposal.key);
    byName.set(proposal.name, keys);
    counts.set(proposal.key, (counts.get(proposal.key) ?? 0) + 1);
    return proposal;
  });
  const labels = new Map<string, string>();
  const used = new Set(byName.keys());
  return proposals.map(({ owner, key, name, folderOnly, guess, group, drop }) => {
    const collision = (byName.get(name)?.size ?? 0) > 1;
    if (collision && !labels.has(key)) {
      const prefix = owner.map((part) => part.replace(/\.zip$/i, '')).join(' ') || 'Drop ' + drop;
      const base = (prefix + ' ' + name).slice(-244);
      let label = base;
      for (let n = 2; used.has(label); n++) label = base + ' (' + n + ')';
      used.add(label);
      labels.set(key, label);
    }
    const folder = !collision && folderOnly && (counts.get(key) ?? 0) > 1 ? name : '';
    return {
      key,
      group,
      reactor: name,
      name: labels.get(key) ?? (folder ? '' : name),
      folder,
      ask: guess || collision,
    };
  });
}

function identify(item: DropItem, inspection: SourceFileInspection | undefined, reactor: RegExp) {
  const parts = item.path.split('/');
  const stem = fileStem(parts.pop() ?? '').replace(
    /[ _.-]+(controller|offline|online|samples?|assay|analy[sz]er|cedex|counts|data|export)([ _.-].*)?$/i,
    ''
  );
  const sheet = inspection?.container?.kind === 'workbook' ? inspection.container.sheet : '';
  const nearest = parts.findLastIndex((part) => reactor.test(part));
  const direct = [sheet, stem].find((value) => reactor.test(value));
  const folder = parts[nearest];
  const identifier = direct || folder;
  const vessel = inspection?.vessels?.[0];
  const conflict = vessel && identifier && vessel !== identifier;
  const name = conflict ? '' : vessel || identifier || stem;
  const owner = nearest >= 0 && (!direct || folder === direct) ? parts.slice(0, nearest) : parts;
  const drop = item.dropId ?? 1;
  const group = JSON.stringify([drop, owner]);
  return {
    name,
    owner,
    group,
    drop,
    key: JSON.stringify([group, name || item.path]),
    folderOnly: !direct && !!folder && !vessel,
    guess: !identifier && !vessel,
  };
}
