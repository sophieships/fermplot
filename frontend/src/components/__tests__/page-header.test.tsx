import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { PageHeader } from '@/components/page-header';
import { Button } from '@/components/ui/button';

describe('PageHeader', () => {
  it('renders the title as the page heading, with its description and actions', () => {
    render(
      <PageHeader
        title="Runs"
        description="Every run this workspace holds."
        actions={<Button variant="cta">Upload</Button>}
      />
    );

    expect(screen.getByRole('heading', { level: 1, name: 'Runs' })).toBeInTheDocument();
    expect(screen.getByText('Every run this workspace holds.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Upload' })).toBeInTheDocument();
  });

  it('renders no description paragraph and no actions row when neither is given', () => {
    const { container } = render(<PageHeader title="Dashboard" />);

    expect(container.querySelector('p')).toBeNull();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('accepts one cta action beside any number of ordinary ones', () => {
    render(
      <PageHeader
        title="Compare"
        actions={
          <>
            <Button variant="outline">Reset</Button>
            <Button variant="cta">Compare</Button>
            <Button variant="secondary">Export</Button>
          </>
        }
      />
    );

    expect(screen.getByRole('button', { name: 'Compare' })).toBeInTheDocument();
  });

  it('throws outside production when a screen asks for two cta actions', () => {
    expect(() =>
      render(
        <PageHeader
          title="Runs"
          actions={
            <>
              <Button variant="cta">Upload</Button>
              <Button variant="cta">New run</Button>
            </>
          }
        />
      )
    ).toThrow(/one <Button variant="cta">, found 2/);
  });

  it('finds a wrapped cta action rather than only the direct children', () => {
    expect(() =>
      render(
        <PageHeader
          title="Runs"
          actions={
            <div>
              <span>
                <Button variant="cta">Upload</Button>
              </span>
              <Button variant="cta">New run</Button>
            </div>
          }
        />
      )
    ).toThrow(/found 2/);
  });

  it('counts cta Buttons by element type, not by a class or a label', () => {
    // A button from somewhere else that happens to spell "cta", and a real Button whose
    // variant is not cta: neither is the orange action the rule is about.
    render(
      <PageHeader
        title="Runs"
        actions={
          <>
            <button type="button" className="cta">
              Not our button
            </button>
            <Button className="cta">Ordinary</Button>
            <Button variant="cta">Upload</Button>
          </>
        }
      />
    );

    expect(screen.getByRole('button', { name: 'Upload' })).toBeInTheDocument();
  });
});
