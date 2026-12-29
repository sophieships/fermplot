import { type RenderAppOptions, renderApp } from '@/__tests__/test-app';
import RunDetailView from '@/features/runs/run-detail-view';

export function renderPage(url: string, options: Omit<RenderAppOptions, 'url'> = {}) {
  return renderApp(<RunDetailView />, { ...options, url });
}
