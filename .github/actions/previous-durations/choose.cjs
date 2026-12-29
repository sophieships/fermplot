const RUNS = 3;

// A run that lost a shard's durations would skew the average toward the shards it kept, and
// every shard uploads a split, so the splits say how many durations a complete run has.
function isComplete(artifacts) {
  const count = (prefix) =>
    artifacts.filter(({ name, expired }) => name.startsWith(prefix) && !expired).length;
  const durations = count('integration-durations-');
  return durations > 0 && durations === count('integration-split-');
}

// The ids of the newest green merge-train runs that kept every shard's durations, at most RUNS.
async function chooseRuns({ github, context }) {
  const chosen = [];
  const pages = github.paginate.iterator(github.rest.actions.listWorkflowRuns, {
    ...context.repo, workflow_id: 'ci.yml', event: 'workflow_dispatch', status: 'success', per_page: 100,
  });
  for await (const { data } of pages) {
    for (const run of data) {
      if (!run.head_branch?.startsWith('train/')) continue;
      const artifacts = await github.paginate(github.rest.actions.listWorkflowRunArtifacts, {
        ...context.repo, run_id: run.id, per_page: 100,
      });
      if (isComplete(artifacts)) chosen.push(run.id);
      if (chosen.length === RUNS) return chosen;
    }
  }
  return chosen;
}

module.exports = { chooseRuns };
