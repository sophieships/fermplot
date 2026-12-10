import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { CohortTableSheet } from '../components/cohort-table-sheet';
import { cohortPanels } from '../lib/compare-cohort';
import { compareEvidenceDraft } from '../lib/compare-evidence';
import { cohortBundleCsv, cohortBundleLongCsv, cohortPanelCsv } from '../lib/compare-export';
import { assaySeries } from './compare-assay-fixtures';
import { comparison, RUN_A } from './compare-view-fixtures';

const runNames = new Map([[RUN_A, 'Run A']]);

function panelFor(...assays: ReturnType<typeof assaySeries>[]) {
  return cohortPanels({
    comparison: { ...comparison([]), assay_series: assays },
    metricCodes: ['methanol_conc'],
    runIds: [RUN_A],
    runNames,
    runStyles: new Map(),
    units: 'strict',
    mode: 'relative',
  })[0];
}

describe('Compare assay observations', () => {
  it('shows the sample name or code and the observation origin in the table', () => {
    render(
      <CohortTableSheet
        panel={panelFor(assaySeries())}
        xMode="relative"
        clockOriginMs={null}
        onOpenChange={vi.fn()}
      />
    );
    expect(screen.getByRole('columnheader', { name: 'Sample' })).toBeVisible();
    expect(screen.getByRole('row', { name: /First draw.*Uploaded file · sample/ })).toBeVisible();
    expect(screen.getByRole('row', { name: /S-2.*Uploaded file · sample/ })).toBeVisible();
  });

  it('exports the observation origin and sample identity in long CSV', () => {
    const panel = panelFor(assaySeries(RUN_A, { sample_names: ['=1+1', null] }));
    const [head, first, second] = cohortBundleLongCsv([panel], 'elapsed').split('\n');
    expect(head).toMatch(/observation_origin,sample_id,sample_code,sample_name$/);
    expect(first).toContain('2026-01-01T00:00:00Z,,2,good,');
    expect(first).toContain('""kind"":""assay_result""');
    expect(first).toMatch(/,eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee,S-1,'=1\+1$/);
    expect(second).toMatch(/,ffffffff-ffff-4fff-8fff-ffffffffffff,S-2,$/);
  });

  it('exports sample columns next to observation times in both wide CSV exports', () => {
    const panel = panelFor(assaySeries());
    for (const csv of [cohortPanelCsv(panel, 'elapsed'), cohortBundleCsv([panel], 'elapsed')]) {
      const [, head, first] = csv.split('\n');
      expect(head).toMatch(
        /methanol-assay — source_time_hours,methanol-assay — sample_id,methanol-assay — sample_code,methanol-assay — sample_name$/
      );
      expect(first).toMatch(
        /2026-01-01T00:00:00Z,,eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee,S-1,First draw$/
      );
    }
  });

  it('refuses to build a draft when the only plotted series is an assay', () => {
    expect(
      compareEvidenceDraft({
        comparison: { ...comparison([], [RUN_A]), assay_series: [assaySeries()] },
        runIds: [RUN_A],
        runNames,
        alignment: 'elapsed',
        metricNames: ['Methanol'],
        xDomain: null,
        showInvalidated: false,
        units: 'strict',
        eventBands: [],
      })
    ).toBeNull();
  });
});
