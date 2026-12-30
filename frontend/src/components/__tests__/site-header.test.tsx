import { fireEvent, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { openModalId, renderInChrome } from '@/__tests__/app-chrome';
import { BreadcrumbTitleProvider, usePublishBreadcrumbTitle } from '../breadcrumb-title-provider';
import { SiteHeader } from '../site-header';

function PublishedTitle({ title }: { title: string | null }): null {
  usePublishBreadcrumbTitle(title);
  return null;
}

function renderHeader(url: string, title: string | null = null) {
  return renderInChrome(
    <BreadcrumbTitleProvider>
      <SiteHeader />
      <PublishedTitle title={title} />
    </BreadcrumbTitleProvider>,
    { url }
  );
}

function trail(): HTMLElement {
  return screen.getByRole('navigation', { name: 'breadcrumb' });
}

describe('SiteHeader breadcrumbs', () => {
  it('shows the run name once the run page publishes it', async () => {
    await renderHeader('/runs/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', 'Fed-batch 12');

    expect(within(trail()).getByRole('link', { name: 'Runs' })).toHaveAttribute('href', '/runs');
    expect(within(trail()).getByText('Fed-batch 12')).toHaveAttribute('aria-current', 'page');
  });
});

describe('SiteHeader search', () => {
  beforeEach(() => {
    vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue('Mozilla/5.0 (Macintosh)');
    return () => vi.restoreAllMocks();
  });

  it('opens the command palette from the search trigger', async () => {
    await renderHeader('/runs');

    const trigger = screen.getByRole('button', { name: /Search/ });
    expect(trigger).toHaveTextContent('⌘ + K');

    fireEvent.click(trigger);
    expect(openModalId()).toBe('search');
  });
});
