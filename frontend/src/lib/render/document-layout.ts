import { cn } from '@/lib/utils';
import type { PublicationLayout } from '@/lib/validation/publication-layout.schema';

export const DOCUMENT_GRID = 'grid min-w-0 grid-cols-1 md:grid-cols-2 print:grid-cols-2';

export function documentItemClasses(layouts: readonly PublicationLayout[]): string[] {
  const classes: string[] = [];
  let secondInPair = false;
  for (const [index, layout] of layouts.entries()) {
    const next = layouts[index + 1];
    const firstInPair: boolean =
      !secondInPair && layout.width === 'half' && next?.width === 'half' && !next.page_break_before;
    classes.push(
      cn(
        'min-w-0',
        !firstInPair && !secondInPair && 'md:col-span-2 print:col-span-2',
        layout.page_break_before && 'print:break-before-page'
      )
    );
    secondInPair = firstInPair;
  }
  return classes;
}
