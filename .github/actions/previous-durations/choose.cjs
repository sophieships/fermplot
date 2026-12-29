const RUNS = 3;
const SHARD_JOB = /^Backend integration \((\d+)\)$/;

// The run's own jobs say which shards it had; expired artifacts can leave the listing.
function isComplete(jobs, artifacts) {
  const shards = jobs.flatMap(({ name }) => SHARD_JOB.exec(name)?.[1] ?? []);
  const kept = new Set(artifacts.filter(({ expired }) => !expired).map(({ name }) => name));
  return shards.length > 0 && shards.every((shard) => kept.has(`integration-durations-${shard}`));
}

// The ids of the newest green merge-train runs that kept every shard's durations, at most RUNS.
async function chooseRuns({ github, context }) {
  const { listJobsForWorkflowRun, listWorkflowRunArtifacts, listWorkflowRuns } = github.rest.actions;
  const chosen = [];
  const pages = github.paginate.iterator(listWorkflowRuns, {
    ...context.repo, workflow_id: 'ci.yml', event: 'workflow_dispatch', status: 'success', per_page: 100,
  });
  for await (const { data } of pages) {
    for (const run of data) {
      if (!run.head_branch?.startsWith('train/')) continue;
      const query = { ...context.repo, run_id: run.id, per_page: 100 };
      const [jobs, artifacts] = await Promise.all([
        github.paginate(listJobsForWorkflowRun, query),
        github.paginate(listWorkflowRunArtifacts, query),
      ]);
      if (isComplete(jobs, artifacts)) chosen.push(run.id);
      if (chosen.length === RUNS) return chosen;
    }
  }
  return chosen;
}

module.exports = { chooseRuns };
