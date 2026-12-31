import { createElement } from 'react';
import { Skeleton } from '@/components/ui/skeleton';
import { dynamic } from '@/lib/dynamic';
import { logError } from '@/lib/error-utils';

export { FolderInbox } from './components/folder-inbox';
export { LastDrop } from './components/last-drop';
export { type DropItem, dropped } from './lib/drop';

const loadEditor = () =>
  import('./components/experiment-drop').then((module) => module.ExperimentDrop);

export function preloadExperimentDrop() {
  void loadEditor().catch((error: unknown) =>
    logError(error, { operation: 'preloadExperimentDrop' })
  );
}

export const ExperimentDrop = dynamic(loadEditor, {
  loading: () => createElement(Skeleton, { className: 'mt-6 h-40 w-full' }),
});
