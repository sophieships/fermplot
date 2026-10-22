import { expect, it } from 'vitest';
import { manifestFixture } from '@/features/reports/__tests__/report-test-fixtures';
import { ExportPublicationManifestSchema, renderPublicationHtml } from '../publication-html';

it('renders the four-kinds publication byte for byte as the golden HTML export', async () => {
  const manifest = ExportPublicationManifestSchema.parse(manifestFixture('four-kinds'));

  await expect(
    renderPublicationHtml(manifest).html,
    'if the change is intended, run `make golden-exports` and commit the result'
  ).toMatchFileSnapshot('../../../../docs/contracts/fixtures/golden/publication-four-kinds.html');
});
