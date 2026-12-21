import { delay, type observe } from './open-run';

export type Sample = Awaited<ReturnType<typeof observe>> & { round: number; repeat: number };

function median(values: number[]) {
  if (values.length !== 3) throw new Error('Incomplete open-run trial');
  return values.sort((a, b) => a - b)[1];
}

function phases(rows: Sample[]) {
  const repeats = rows.map((row) => {
    const detail = row.requests.find((r) => r.route === 'detail');
    const read = row.requests.find((r) => r.route === 'discovery');
    if (detail?.app === undefined || read?.app === undefined)
      throw new Error('Missing detail or discovery Server-Timing');
    return {
      repeat: row.repeat,
      total: row.total,
      detail: detail.app,
      app: read.app,
      afterData: row.frame - read.end,
      frameToPointer: row.frameToPointer,
      pointerToCard: row.pointerToCard,
    };
  });
  return {
    repeats,
    total: median(repeats.map((r) => r.total)),
    detail: median(repeats.map((r) => r.detail)),
    app: median(repeats.map((r) => r.app)),
    afterData: median(repeats.map((r) => r.afterData)),
    frameToPointer: median(repeats.map((r) => r.frameToPointer)),
    pointerToCard: median(repeats.map((r) => r.pointerToCard)),
  };
}

type Times = Omit<ReturnType<typeof phases>, 'repeats'>;

function differences(baseline: Times, candidate: Times) {
  return {
    change: candidate.total - baseline.total,
    detail: candidate.detail - baseline.detail,
    app: candidate.app - baseline.app,
    afterData: candidate.afterData - baseline.afterData,
    frameToPointer: candidate.frameToPointer - baseline.frameToPointer,
    pointerToCard: candidate.pointerToCard - baseline.pointerToCard,
  };
}

export function compare(samples: Sample[]) {
  const pairs = [1, 2, 3].flatMap((round) => {
    const block = samples.filter((sample) => sample.round === round && sample.correct);
    const reference = phases(block.filter((s) => s.arm === 'reference'));
    return (['self', 'server', 'render'] as const).map((arm) => {
      const candidate = phases(block.filter((s) => s.arm === arm));
      const delta = differences(reference, candidate);
      const repeats = candidate.repeats.map((row) => {
        const base = reference.repeats.find((r) => r.repeat === row.repeat);
        if (!base) throw new Error('Missing paired reference');
        return { repeat: row.repeat, ...differences(base, row) };
      });
      const margin = Math.max(50, 0.05 * reference.total);
      const expected = arm === 'self' ? 0 : delay;
      const matched =
        Math.abs(delta.change - expected) <= margin &&
        Math.abs(delta.app - (arm === 'server' ? delay : 0)) <= margin &&
        Math.abs(delta.afterData - (arm === 'render' ? delay : 0)) <= margin;
      return {
        round,
        arm,
        baseline: reference.total,
        candidate: candidate.total,
        ratio: candidate.total / reference.total,
        ...delta,
        margin,
        matched,
        repeats,
      };
    });
  });
  console.table(
    pairs.map(({ repeats, ...pair }) =>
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
