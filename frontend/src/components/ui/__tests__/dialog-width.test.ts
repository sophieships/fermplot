import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

// #905: tailwind-merge keeps both `sm:max-w-lg` from DialogContent's base class and an
// unprefixed `max-w-*` from the call site, and the media-query rule wins from 640px up, so
// the dialog silently renders at the base width. Only a source scan catches new call sites.
const SRC = path.resolve(__dirname, '../../..');
// `=>` is allowed inside the tag so an arrow-function prop does not end the attribute scan.
const DIALOG_CONTENT = /<DialogContent\b(?:=>|[^>])*?>/g;
const CLASS_NAME = /className="([^"]*)"/;
const UNPREFIXED = /(?:^|\s)max-w-/;

function sourceFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) return entry.name === '__tests__' ? [] : sourceFiles(full);
    return entry.name.endsWith('.tsx') ? [full] : [];
  });
}

function widthClasses(file: string): string[] {
  return [...readFileSync(path.join(SRC, file), 'utf8').matchAll(DIALOG_CONTENT)].map(
    (tag) => CLASS_NAME.exec(tag[0])?.[1] ?? ''
  );
}

describe('dialog width overrides', () => {
  const files = sourceFiles(SRC).filter((f) => f !== path.join(SRC, 'components/ui/dialog.tsx'));

  it('reads a width override written after an arrow-function prop', () => {
    expect(widthClasses('features/experiments/components/experiment-run-unassign.tsx')).toEqual([
      'max-h-[85dvh] overflow-y-auto sm:max-w-2xl',
    ]);
  });

  it('widens both board dialogs', () => {
    expect(widthClasses('features/boards/components/board-add-item.tsx')).toEqual([
      'max-h-[90svh] overflow-y-auto sm:max-w-3xl',
    ]);
    expect(widthClasses('features/boards/components/board-narrative-composer.tsx')).toEqual([
      'max-h-[90svh] overflow-y-auto sm:max-w-3xl',
    ]);
  });

  it('scopes every width override to sm: so it beats the base width', () => {
    const offenders = files.flatMap((f) =>
      [...readFileSync(f, 'utf8').matchAll(DIALOG_CONTENT)]
        .map((tag) => CLASS_NAME.exec(tag[0])?.[1] ?? '')
        .filter((classes) => UNPREFIXED.test(classes))
        .map((classes) => `${path.relative(SRC, f)}: ${classes}`)
    );

    expect(offenders).toEqual([]);
  });
});
