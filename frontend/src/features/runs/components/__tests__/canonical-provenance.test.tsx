import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { MetricHoverCard, type MetricHoverRow } from '@/components/charts/metric-hover-card';
import { fixtureDescriptor, fixtureOrigin } from '@/lib/validation/__tests__/series-fixtures';
import type { MetricPanelSpec } from '../metric-panel-grid';
import { MetricTableSheet } from '../metric-table-sheet';

const converted: MetricHoverRow = {
  code: 'glucose',
  name: 'Glucose',
  unit: 'g/L',
  value: 1,
  observationHours: 6,
  nearby: true,
  slot: 0,
  quality: 'good',
  reported: { value: 1000, unit: 'mg/L' },
};

function panel(assayPoints: MetricPanelSpec['assayPoints']): MetricPanelSpec {
  return {
    descriptor: fixtureDescriptor(),
    descriptors: [fixtureDescriptor()],
    observationOrigins: assayPoints.map((_, index) => fixtureOrigin(index)),
    code: 'glucose',
    metricCode: 'glucose',
    name: 'Glucose',
    unit: 'g/L',
    points: [],
    chartPoints: [],
    gapSpans: [],
    qualities: [],
    flaggedPoints: [],
    assayPoints,
    toleranceHours: 1,
    footnote: '',
  };
}

describe('canonical value provenance', () => {
  it('labels the hover value with the canonical unit and the value as reported', () => {
    render(
      <MetricHoverCard
        hours={6}
        clockOriginMs={null}
        rows={[converted]}
        slotColor={() => '#000'}
        anchor={{ x: 0, y: 0 }}
      />
    );

    expect(screen.getByTestId('hover-row-value-glucose')).toHaveTextContent(/^1 g\/L$/);
    expect(screen.getByTestId('hover-row-detail-glucose')).toHaveTextContent('reported 1000 mg/L');
  });

  it('omits the reported label when nothing was converted', () => {
    render(
      <MetricHoverCard
        hours={6}
        clockOriginMs={null}
        rows={[{ ...converted, reported: { value: 1, unit: 'g/L' } }]}
        slotColor={() => '#000'}
        anchor={{ x: 0, y: 0 }}
      />
    );

    expect(screen.queryByTestId('hover-row-detail-glucose')).not.toBeInTheDocument();
  });

  it('gives the table sheet a Reported column only when a unit changed', () => {
    const { rerender } = render(
      <MetricTableSheet
        panel={panel([
          {
            hours: 6,
            value: 1,
            unit: 'g/L',
            quality: 'good',
            reported: { value: 1000, unit: 'mg/L' },
          },
        ])}
        clockOriginMs={null}
        onOpenChange={() => undefined}
      />
    );

    expect(screen.getByRole('columnheader', { name: 'Reported' })).toBeInTheDocument();
    expect(screen.getByRole('cell', { name: '1000 mg/L' })).toBeInTheDocument();

    rerender(
      <MetricTableSheet
        panel={panel([
          {
            hours: 6,
            value: 1,
            unit: 'g/L',
            quality: 'good',
            reported: { value: 1, unit: 'g/L' },
          },
        ])}
        clockOriginMs={null}
        onOpenChange={() => undefined}
      />
    );

    expect(screen.queryByRole('columnheader', { name: 'Reported' })).not.toBeInTheDocument();
  });

  it('signs a censored bound in the hover card and the table sheet', () => {
    render(
      <MetricHoverCard
        hours={6}
        clockOriginMs={null}
        rows={[{ ...converted, value: 10.04, censoring: 'left', reported: undefined }]}
        slotColor={() => '#000'}
        anchor={{ x: 0, y: 0 }}
      />
    );
    render(
      <MetricTableSheet
        panel={panel([
          {
            hours: 6,
            value: 10.04,
            unit: 'g/L',
            quality: 'good',
            censoring: 'left',
            reported: { value: 10040, unit: 'mg/L' },
          },
        ])}
        clockOriginMs={null}
        onOpenChange={() => undefined}
      />
    );

    expect(screen.getByTestId('hover-row-value-glucose')).toHaveTextContent(/^< 10\.04 g\/L$/);
    expect(screen.getByRole('cell', { name: '< 10.04' })).toBeInTheDocument();
    expect(screen.getByRole('cell', { name: '< 10040 mg/L' })).toBeInTheDocument();
  });
});
