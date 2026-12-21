import { delay, type observe } from './open-run';

export type Sample = Awaited<ReturnType<typeof observe>> & { round: number; repeat: number };

function median(values: number[]) {
  if (values.length !== 3) throw new Error('Incomplete open-run trial');
  return values.sort((a, b) => a - b)[1];
}

function phases(rows: Sample[]) {
  const reads = rows.map((row) => {
    const read = row.requests.find((r) => r.route === 'discovery');
    if (read?.app === undefined) throw new Error('Missing discovery Server-Timing');
    return { app: read.app, afterData: row.frame - read.end };
  });
  return {
    total: median(rows.map((r) => r.total)),
    app: median(reads.map((r) => r.app)),
    afterData: median(reads.map((r) => r.afterData)),
  };
}

export function compare(samples: Sample[]) {
  const pairs = [1, 2, 3].flatMap((round) => {
    const block = samples.filter((sample) => sample.round === round && sample.correct);
    const reference = phases(block.filter((s) => s.arm === 'reference'));
    return (['self', 'server', 'render'] as const).map((arm) => {
      const candidate = phases(block.filter((s) => s.arm === arm));
      const change = candidate.total - reference.total;
      const app = candidate.app - reference.app;
      const afterData = candidate.afterData - reference.afterData;
      const margin = Math.max(50, 0.05 * reference.total);
      const expected = arm === 'self' ? 0 : delay;
      const matched =
        Math.abs(change - expected) <= margin &&
        Math.abs(app - (arm === 'server' ? delay : 0)) <= margin &&
        Math.abs(afterData - (arm === 'render' ? delay : 0)) <= margin;
      return {
        round,
        arm,
        baseline: reference.total,
        candidate: candidate.total,
        change,
        ratio: candidate.total / reference.total,
        app,
        afterData,
        margin,
        matched,
      };
    });
  });
  console.table(
    pairs.map((pair) =>
      Object.fromEntries(
        Object.entries(pair).map(([k, v]) => [k, typeof v === 'number' ? Number(v.toFixed(2)) : v])
      )
    )
  );
  const controls = (['self', 'server', 'render'] as const).map((arm) => {
    const group = pairs.filter((p) => p.arm === arm);
    return {
      arm,
      medianChange: median(group.map((p) => p.change)),
      outcome: group.every((p) => p.matched) ? 'within tolerance' : 'inconclusive',
    };
  });
  console.table(controls);
  return { pairs, controls };
}
