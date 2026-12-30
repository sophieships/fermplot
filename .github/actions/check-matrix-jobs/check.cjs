// The legs each matrix job in ci.yml runs, by job id.
const MATRIX_JOBS = {
  'backend-unit': { name: 'Backend unit tests', legs: 2 },
  'backend-integration': { name: 'Backend integration', legs: 8 },
  'pr-gate-integration': { name: 'Pull-request gate integration (core and selected)', legs: 4 },
  synth: { name: 'Synthetic-data generator tests', legs: 3 },
  'frontend-test': { name: 'Frontend unit tests', legs: 2 },
};
const POLL_MS = 5_000;
const WAIT_MS = 120_000;

function expectedLegs(needs) {
  return Object.entries(MATRIX_JOBS)
    .filter(([id]) => needs[id].result !== 'skipped')
    .flatMap(([, { name, legs }]) => Array.from({ length: legs }, (_, i) => `${name} (${i + 1})`));
}

async function check({
  github,
  context,
  core,
  needs,
  attempt,
  now = () => performance.now(),
  sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
}) {
  const expected = expectedLegs(needs);
  if (!expected.length) return;
  const deadline = now() + WAIT_MS;
  for (;;) {
    // A partial rerun's attempt also lists the legs it carried over from the attempt before.
    const jobs = await github.paginate(github.rest.actions.listJobsForWorkflowRunAttempt, {
      owner: context.repo.owner,
      repo: context.repo.repo,
      run_id: context.runId,
      attempt_number: attempt,
      per_page: 100,
    });
    const legs = expected.map((name) => ({ name, job: jobs.find((job) => job.name === name) }));
    const unresolved = legs.filter(({ job }) => job?.status !== 'completed');
    const failed = legs.filter(
      ({ job }) => job?.status === 'completed' && job.conclusion !== 'success',
    );
    // The jobs API lags, so a leg can be missing or in progress after `needs` finished.
    const expired = now() + POLL_MS > deadline;
    if (failed.length || !unresolved.length || expired) {
      const problems = expired || failed.length ? [...failed, ...unresolved] : [];
      for (const { name, job } of problems) {
        core.error(`${name}: ${job ? `${job.status} ${job.conclusion ?? ''}`.trim() : 'missing'}`);
      }
      if (problems.length) core.setFailed(`${problems.length} matrix leg(s) did not succeed.`);
      return;
    }
    await sleep(POLL_MS);
  }
}

module.exports = { MATRIX_JOBS, check };
