import type { GasInput, GasSeries, GasSourceDeclaration } from '@/lib/api/endpoints/run-gas';

export const GAS_SOURCE_MISSING = {
  detail: { code: 'gas_source_missing', message: 'This run is missing a gas source declaration.' },
};

function measurement(metric_id: string): GasInput {
  return { metric_id, source_kind: 'measurements' };
}

export const dryAirGasSource = {
  gas: {
    form: 'composition',
    lines: {
      Air: {
        flow: measurement('id-air'),
        flow_basis: 'dry',
        fraction_basis: 'dry',
        oxygen: { constant: 0.2095 },
        carbon_dioxide: { constant: 0.0004 },
        water: null,
        inert: null,
      },
    },
    outlet: {
      fraction_basis: 'dry',
      oxygen: measurement('id-exhaust_o2'),
      carbon_dioxide: measurement('id-exhaust_co2'),
      water: null,
      flow: null,
      inert: null,
    },
  },
} satisfies GasSourceDeclaration;

export function derivedGas(
  metric: string,
  unit: string,
  value: number,
  middle: { value: number | null; reason?: string } = { value }
): GasSeries {
  return {
    metric,
    unit,
    origin: 'derived',
    points: [
      { time_hours: 0, value },
      { time_hours: 6, ...middle },
      { time_hours: 12, value },
    ],
  };
}
