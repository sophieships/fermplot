import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { APIError } from '@/lib/api/errors';
import { ArtifactEditor } from '../components/artifact-authoring';
import { emptyDraft } from '../lib/artifact-drafts';
import { ids, kindsRead } from './artifact-test-fixtures';

vi.mock('@/lib/api/endpoints/artifacts', () => ({
  artifactsAPI: { preview: vi.fn(), create: vi.fn(), kinds: vi.fn() },
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: 'technician' } },
    isSwitching: false,
  }),
}));
vi.mock('../components/artifact-chart-canvas', () => ({
  default: ({ chart }: { chart: { metricName: string } }) => (
    <div data-testid="chart">{chart.metricName}</div>
  ),
}));

const preview = vi.mocked(artifactsAPI.preview);
const create = vi.mocked(artifactsAPI.create);
const kinds = vi.mocked(artifactsAPI.kinds);

function previewRead(payload: unknown) {
  return {
    schema_version: 1 as const,
    kind: 'timeseries:v1' as const,
    definition_hash: 'b'.repeat(64),
    input_vector_hash: 'c'.repeat(64),
    payload: payload as Record<string, unknown>,
    payload_bytes: 6783,
    warnings: [],
    renderer_profile: 'interactive-v1',
    renderer_build: 'artifact-payload-1',
    captured_at: '2026-09-02T00:00:00Z',
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  kinds.mockResolvedValue(kindsRead());
});

function editor(kind: Parameters<typeof emptyDraft>[0] = 'timeseries:v1') {
  const onSaved = vi.fn();
  renderWithProviders(
    <ArtifactEditor initial={emptyDraft(kind)} onSaved={onSaved} onCancel={vi.fn()} />
  );
  return onSaved;
}

describe('artifact authoring', () => {
  it('refuses an incomplete definition without calling the server', async () => {
    const user = userEvent.setup();
    editor();
    await user.click(screen.getByRole('button', { name: 'Preview' }));
    expect(await screen.findByText('This definition is not complete:')).toBeInTheDocument();
    expect(preview).not.toHaveBeenCalled();
  });

  it('sends the closed specification the fields describe', async () => {
    preview.mockResolvedValue(previewRead(artifactFixture('timeseries-v1')));
    const user = userEvent.setup();
    editor();
    await user.type(screen.getByLabelText('Title'), 'Titer');
    await user.type(screen.getByLabelText('Run IDs'), ids.run);
    await user.clear(screen.getByLabelText(/Point budget/));
    await user.type(screen.getByLabelText(/Point budget/), '250');
    await user.click(screen.getByRole('button', { name: 'Preview' }));

    await waitFor(() => expect(preview).toHaveBeenCalled());
    expect(preview.mock.calls[0][0]).toMatchObject({
      kind: 'timeseries:v1',
      title: 'Titer',
      query: {
        kind: 'series',
        series_representation: 'acquisition-v1',
        run_ids: [ids.run],
        point_budget: 250,
        quality: ['good', 'suspect'],
      },
    });
  });

  it('draws the preview with the renderer the saved evidence uses', async () => {
    preview.mockResolvedValue(previewRead(artifactFixture('timeseries-v1')));
    const user = userEvent.setup();
    editor();
    await user.type(screen.getByLabelText('Title'), 'Titer');
    await user.type(screen.getByLabelText('Run IDs'), ids.run);
    await user.click(screen.getByRole('button', { name: 'Preview' }));

    expect(await screen.findByTestId('chart')).toHaveTextContent('Synthetic artifact titer');
    expect(
      screen.getByText(/No artifact, version or materialization exists yet/)
    ).toBeInTheDocument();
  });

  it('reports a refused preview as preparing nothing', async () => {
    preview.mockRejectedValue(new APIError(422, 'Unprocessable', { detail: { code: 'refused' } }));
    const user = userEvent.setup();
    editor();
    await user.type(screen.getByLabelText('Title'), 'Titer');
    await user.type(screen.getByLabelText('Run IDs'), ids.run);
    await user.click(screen.getByRole('button', { name: 'Preview' }));
    expect(await screen.findByText(/nothing was prepared/)).toBeInTheDocument();
  });

  it('names the ceiling a refused selection exceeded', async () => {
    preview.mockRejectedValue(
      new APIError(422, 'Unprocessable', {
        detail: {
          code: 'scientific_query_refused',
          refusals: [{ limit: 'series_runs', requested: 40, allowed: 12 }],
        },
      })
    );
    const user = userEvent.setup();
    editor();
    await user.type(screen.getByLabelText('Title'), 'Titer');
    await user.type(screen.getByLabelText('Run IDs'), ids.run);
    await user.click(screen.getByRole('button', { name: 'Preview' }));
    expect(
      await screen.findByText(
        /runs in a series selection: 40 requested, 12 allowed/
      )
    ).toBeInTheDocument();
  });

  it('reports a preparation the scientific reads could not answer as saving nothing', async () => {
    preview.mockRejectedValue(
      new APIError(503, 'Service Unavailable', {
        detail: { code: 'scientific_read_unavailable' },
      })
    );
    const user = userEvent.setup();
    editor();
    await user.type(screen.getByLabelText('Title'), 'Titer');
    await user.type(screen.getByLabelText('Run IDs'), ids.run);
    await user.click(screen.getByRole('button', { name: 'Preview' }));
    expect(
      await screen.findByText(/scientific read service is busy and answered nothing/)
    ).toBeInTheDocument();
  });

  it('offers background preparation only for a kind the catalogue supports', async () => {
    editor();
    const select = await screen.findByLabelText('Preparation');
    await waitFor(() =>
      expect(
        within(select).getByRole('option', { name: 'Prepare in the background' })
      ).toBeInTheDocument()
    );
  });

  it('says a narrative is prepared inline instead of offering a request it would refuse', async () => {
    editor('markdown:v1');
    const select = await screen.findByLabelText('Preparation');
    expect(
      await screen.findByText(/Narrative evidence is prepared inline/)
    ).toBeInTheDocument();
    expect(
      within(select).queryByRole('option', { name: 'Prepare in the background' })
    ).not.toBeInTheDocument();
  });

  it('reports an unsupported preview payload rather than drawing part of it', async () => {
    preview.mockResolvedValue(previewRead(artifactFixture('timeseries-unequal-lengths')));
    const user = userEvent.setup();
    editor();
    await user.type(screen.getByLabelText('Title'), 'Titer');
    await user.type(screen.getByLabelText('Run IDs'), ids.run);
    await user.click(screen.getByRole('button', { name: 'Preview' }));
    expect(
      await screen.findByText(/does not match any schema this build renders/)
    ).toBeInTheDocument();
    expect(screen.queryByTestId('chart')).not.toBeInTheDocument();
  });

  it('saves with an idempotency key and hands back the committed artifact', async () => {
    create.mockResolvedValue({
      receipt_id: ids.request,
      operation: 'artifacts.create',
      idempotency_key: 'k',
      status_code: 201,
      committed_at: '2026-09-02T00:00:00Z',
      result: { kind: 'artifact', id: ids.artifact, record_revision: '1' },
    });
    const user = userEvent.setup();
    const onSaved = editor();
    await user.type(screen.getByLabelText('Title'), 'Titer');
    await user.type(screen.getByLabelText('Run IDs'), ids.run);
    await user.click(screen.getByRole('button', { name: 'Save artifact' }));

    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(ids.artifact));
    expect(create.mock.calls[0][1]).toBe('inline');
    expect(create.mock.calls[0][2]).toMatch(/^ui-/);
  });

  it('refuses a role-scoped count KPI at the form, before the request', async () => {
    const user = userEvent.setup();
    editor('kpi:v1');
    await user.type(screen.getByLabelText('Title'), 'Eligible runs');
    await user.type(screen.getByLabelText('Experiment ID'), ids.experiment);
    await user.type(screen.getByLabelText('Response ID'), ids.response);
    await user.selectOptions(screen.getByLabelText('Statistic'), 'eligible_count');
    await user.selectOptions(screen.getByLabelText('Sample role'), 'treatment');
    await user.click(screen.getByRole('button', { name: 'Preview' }));

    expect(
      await screen.findByText('sample_role: A role-scoped KPI names a descriptive statistic')
    ).toBeInTheDocument();
    expect(preview).not.toHaveBeenCalled();
  });

  it('reorders narrative blocks from the keyboard', async () => {
    const user = userEvent.setup();
    editor('markdown:v1');
    await user.click(screen.getByRole('button', { name: 'Add heading' }));
    await user.type(screen.getByLabelText('Paragraph'), 'The treatment ran higher.');
    await user.type(screen.getByLabelText('Heading'), 'Findings');

    const moveUp = screen.getAllByRole('button', { name: 'Move up' })[1];
    moveUp.focus();
    await user.keyboard('{Enter}');

    const legends = screen.getAllByRole('group').map((group) => group.textContent ?? '');
    expect(legends[0]).toContain('heading 1');
    expect(legends[1]).toContain('paragraph 2');
    expect(screen.getAllByRole('button', { name: 'Move up' })[0]).toBeDisabled();
  });

  it('leaves the keyboard on the block that moved', async () => {
    const user = userEvent.setup();
    editor('markdown:v1');
    await user.click(screen.getByRole('button', { name: 'Add heading' }));
    await user.type(screen.getByLabelText('Heading'), 'Findings');

    screen.getAllByRole('button', { name: 'Move up' })[1].focus();
    await user.keyboard('{Enter}');

    const [heading] = screen.getAllByRole('group');
    expect(heading.textContent).toContain('heading 1');
    expect(within(heading).getByRole('button', { name: 'Move down' })).toHaveFocus();
  });

  it('sends a narrative as closed nodes, never as markup', async () => {
    preview.mockResolvedValue(previewRead(artifactFixture('markdown-v1')));
    const user = userEvent.setup();
    editor('markdown:v1');
    await user.type(screen.getByLabelText('Title'), 'Findings');
    await user.type(screen.getByLabelText('Paragraph'), '<script>alert(1)</script>');
    await user.click(screen.getByRole('button', { name: 'Preview' }));

    await waitFor(() => expect(preview).toHaveBeenCalled());
    expect(preview.mock.calls[0][0]).toMatchObject({
      kind: 'markdown:v1',
      blocks: [
        { type: 'paragraph', content: [{ type: 'text', value: '<script>alert(1)</script>' }] },
      ],
    });
  });
});
