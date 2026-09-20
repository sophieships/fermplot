import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

// #905: tailwind-merge keeps both `sm:max-w-lg` from DialogContent's base class and an
// unprefixed `max-w-*` from the call site, because a modifier makes them different groups.
// The media-query rule then wins from 640px up and the dialog silently renders at the base
// width. Nothing throws and no rendering test sees it, so only a source scan catches it.
const SRC = path.resolve(__dirname, '../../..');
// `=>` is allowed inside the tag so an arrow-function prop does not end the attribute scan.
const DIALOG_CONTENT = /<DialogContent\b(?:=>|[^>])*?>/g;
// A `max-w-*` that no modifier prefixes, whether it is written in a plain className or in a
// quoted string inside `cn(...)`.
const UNPREFIXED_WIDTH = /(?<![\w:-])(max-w-[^\s'"`]+)/;

function sourceFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) return entry.name === '__tests__' ? [] : sourceFiles(full);
    return entry.name.endsWith('.tsx') ? [full] : [];
  });
}

function dialogTags(source: string): string[] {
  return [...source.matchAll(DIALOG_CONTENT)].map((match) => match[0]);
}

function unprefixedWidth(tag: string): string | null {
  return UNPREFIXED_WIDTH.exec(tag)?.[1] ?? null;
}

describe('the DialogContent scan', () => {
  it('reads widths written after an arrow-function prop and inside cn()', () => {
    const tags = dialogTags(`
      <DialogContent onInteractOutside={(event) => event.preventDefault()} className="max-w-3xl">
      <DialogContent className={cn('max-h-[90svh]', wide ? 'max-w-5xl' : 'sm:max-w-3xl')}>
      <DialogContent
        className="max-h-[90svh] overflow-y-auto sm:max-w-2xl"
        aria-describedby={undefined}
      >
    `);

    expect(tags.map(unprefixedWidth)).toEqual(['max-w-3xl', 'max-w-5xl', null]);
  });
});

describe('dialog width overrides', () => {
  it('scopes every width override to sm: so it beats the base width', () => {
    const files = sourceFiles(SRC).filter((f) => f !== path.join(SRC, 'components/ui/dialog.tsx'));
    const tags = files.map((file) => ({ file, tags: dialogTags(readFileSync(file, 'utf8')) }));
    const offenders = tags.flatMap(({ file, tags: found }) =>
      found.flatMap((tag) => {
        const width = unprefixedWidth(tag);
        return width === null
          ? []
          : [`${path.relative(SRC, file)}: write sm:${width} rather than ${width}`];
      })
    );

    expect(tags.flatMap(({ tags: found }) => found).length).toBeGreaterThan(10);
    expect(offenders).toEqual([]);
  });
});
