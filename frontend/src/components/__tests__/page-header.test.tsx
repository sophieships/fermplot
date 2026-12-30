import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { PageHeader } from '@/components/page-header';
import { Button } from '@/components/ui/button';

describe('PageHeader', () => {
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
});
