import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { UnitResolutionNotice } from '../unit-resolution-notice';

describe('UnitResolutionNotice', () => {
  it('renders nothing when every unit resolved and every assay converted', () => {
    const { container } = render(
      <UnitResolutionNotice
        warnings={[
          {
            code: 'duplicate_timestamp',
            message: '2 curated rows share a time',
            count: 2,
            detail: [],
          },
        ]}
        excludedAssays={[]}
      />
    );

    expect(container).toBeEmptyDOMElement();
  });

  it('names the columns whose unit symbol matched no unit, with their row counts', () => {
    render(
      <UnitResolutionNotice
        warnings={[
          {
            code: 'unit_unresolved',
            message: '3 rows in 1 columns report a unit symbol that matches no unit',
            count: 3,
            detail: [
              {
                column_name: 'Glucose (grams/L)',
                unit_symbol: 'grams/L',
                row_count: 3,
                reason: 'unresolved',
              },
            ],
          },
        ]}
        excludedAssays={[]}
      />
    );

    const notice = screen.getByTestId('unit-resolution-notice');
    expect(notice).toHaveTextContent('Glucose (grams/L)');
    expect(notice).toHaveTextContent('3 rows');
  });

  it('separates a column on another dimension from one that matched no unit', () => {
    render(
      <UnitResolutionNotice
        warnings={[
          {
            code: 'unit_unresolved',
            message: '4 rows in 2 columns report a unit the pipeline could not use',
            count: 4,
            detail: [
              {
                column_name: 'Glucose (grams/L)',
                unit_symbol: 'grams/L',
                row_count: 3,
                reason: 'unresolved',
              },
              {
                column_name: 'Glucose (RPM)',
                unit_symbol: 'RPM',
                row_count: 1,
                reason: 'incompatible',
              },
            ],
          },
        ]}
        excludedAssays={[]}
      />
    );

    const notice = screen.getByTestId('unit-resolution-notice');
    expect(notice).toHaveTextContent('matches no unit');
    expect(notice).toHaveTextContent('different dimension');
    expect(notice).toHaveTextContent('Glucose (RPM) (RPM): 1 rows');
  });

  it('counts the assay results excluded from the overlay and names their units', () => {
    render(
      <UnitResolutionNotice
        warnings={[]}
        excludedAssays={[
          { metricCode: 'glucose', reason: 'unconvertible', count: 2, unitSymbols: ['RPM'] },
        ]}
      />
    );

    const notice = screen.getByTestId('unit-resolution-notice');
    expect(notice).toHaveTextContent('glucose (RPM)');
    expect(notice).toHaveTextContent('2 results');
    expect(notice).toHaveTextContent('not overlaid');
  });

  it('separates the results whose unit is not their axis unit from the unconvertible ones', () => {
    render(
      <UnitResolutionNotice
        warnings={[]}
        excludedAssays={[
          { metricCode: 'glucose', reason: 'unconvertible', count: 2, unitSymbols: ['RPM'] },
          { metricCode: 'lactate', reason: 'axis_unit_mismatch', count: 1, unitSymbols: ['mg/L'] },
          { metricCode: 'acetate', reason: 'no_reported_unit', count: 3, unitSymbols: [] },
        ]}
      />
    );

    const notice = screen.getByTestId('unit-resolution-notice');
    expect(notice).toHaveTextContent('could not be converted');
    expect(notice).toHaveTextContent('axis does not state');
    expect(notice).toHaveTextContent('report no unit');
    expect(notice).toHaveTextContent('lactate (mg/L)');
    expect(notice).toHaveTextContent('acetate: 3 results');
  });
});
