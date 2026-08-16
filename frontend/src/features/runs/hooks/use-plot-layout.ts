'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { defaultAxisAssignment, MAX_AXES } from '@/components/charts/run-time-series-layout';
import { logError } from '@/lib/error-utils';
import {
  type AxisId,
  type PlotLayout,
  type PlotLayoutAxis,
  PlotLayoutSchema,
} from '@/lib/validation/plot-layout.schema';
import type { RunDataVariable } from '@/lib/validation/runs.schema';
import { useCurrentUser } from '@/providers/auth-provider';

const STORAGE_PREFIX = 'fermplot.plot-layout.v1';

export interface PlotLayoutControls {
  /** The layout to plot: the stored one folded onto the run's variables, or the auto one. */
  layout: PlotLayout;
  /** Moves a variable to an axis; `null` takes it off the plot. */
  setAxis: (variableName: string, axisId: AxisId | null) => void;
  toggleVariable: (variableName: string) => void;
  resetToAuto: () => void;
  /** True while a stored layout is in force, so the reset has something to undo. */
  isCustom: boolean;
}

/** The unit each variable the run actually delivered carries. */
function unitsByVariable(variables: readonly RunDataVariable[]): Map<string, string | null> {
  return new Map(variables.map((variable) => [variable.variable_name, variable.unit ?? null]));
}

function unitsOnAxis(
  axis: PlotLayoutAxis,
  units: ReadonlyMap<string, string | null>
): Set<string | null> {
  return new Set(axis.variables.map((name) => units.get(name) ?? null));
}

/**
 * Restores the invariants the rest of the chart reads off a layout: no empty
 * axes, ids that match the order the axes are drawn in, and `unit` / `mixed`
 * derived from what is actually on each axis.
 *
 * Deriving rather than carrying them is what keeps a layout honest across
 * edits: an axis the user emptied would otherwise keep claiming a unit, and one
 * they mixed would keep claiming a single scale.
 */
function normalize(
  axes: PlotLayoutAxis[],
  units: ReadonlyMap<string, string | null>
): PlotLayoutAxis[] {
  return axes
    .filter((axis) => axis.variables.length > 0)
    .slice(0, MAX_AXES)
    .map((axis, index) => {
      const distinct = unitsOnAxis(axis, units);
      return {
        id: (index + 1) as AxisId,
        // A mixed axis keeps the unit of its first variable, the way
        // `defaultAxisAssignment` names the axis it folds the overflow into.
        unit: units.get(axis.variables[0]) ?? null,
        variables: axis.variables,
        ...(distinct.size > 1 ? { mixed: true } : {}),
      };
    });
}

/**
 * Folds a stored layout onto the variables the run has now.
 *
 * Variables the run no longer delivers drop out; ones it gained land where
 * {@link defaultAxisAssignment} would have put them -- on the axis already
 * holding their unit, else on a new axis while there is room, else folded into
 * the last one. Not plotting a new variable at all would hide it with no chip
 * to bring it back.
 */
function reconcile(stored: PlotLayout, variables: readonly RunDataVariable[]): PlotLayout {
  const units = unitsByVariable(variables);
  const axes = stored.axes.map((axis) => ({
    ...axis,
    variables: axis.variables.filter((name) => units.has(name)),
  }));
  const placed = new Set(axes.flatMap((axis) => axis.variables));

  for (const variable of variables) {
    if (placed.has(variable.variable_name)) continue;
    const unit = variable.unit ?? null;
    const home = axes.find((axis) => {
      const distinct = unitsOnAxis(axis, units);
      return distinct.size === 1 && distinct.has(unit);
    });

    if (home) home.variables.push(variable.variable_name);
    else if (axes.length < MAX_AXES)
      axes.push({ id: 1, unit, variables: [variable.variable_name] });
    else axes[axes.length - 1].variables.push(variable.variable_name);
  }

  return {
    axes: normalize(axes, units),
    hidden: stored.hidden.filter((name) => units.has(name)),
  };
}

function withVariableOnAxis(
  layout: PlotLayout,
  variables: readonly RunDataVariable[],
  variableName: string,
  axisId: AxisId
): PlotLayout {
  const units = unitsByVariable(variables);
  const axes = layout.axes.map((axis) => ({
    ...axis,
    variables: axis.variables.filter((name) => name !== variableName),
  }));
  const target = axes.find((axis) => axis.id === axisId);

  if (target) target.variables.push(variableName);
  else if (axes.filter((axis) => axis.variables.length > 0).length < MAX_AXES)
    axes.push({ id: axisId, unit: units.get(variableName) ?? null, variables: [variableName] });
  // With four axes already drawn every id exists, so there is no fifth to open
  // and the move is a no-op rather than a silent drop off the plot.
  else return layout;

  return {
    axes: normalize(
      // Ids run with the drawn order, so a newly opened axis sorts into place
      // before `normalize` renumbers.
      [...axes].sort((left, right) => left.id - right.id),
      units
    ),
    hidden: layout.hidden,
  };
}

/**
 * A run's plot layout, remembered per workspace in `localStorage`.
 *
 * Client-side only by decision: there is no per-user preference model on the
 * backend, and adding one is not this feature's job. Everything outside the
 * read/write pair below works off the returned {@link PlotLayout}, so a
 * follow-up that moves the storage server-side only has to replace the effect
 * and `persist`.
 *
 * Keyed by run and workspace, never by the loaded data, so a layout survives
 * the reload the Assays and Quality tabs trigger. Without an active workspace
 * -- the moment before auth resolves -- nothing is read or written, because a
 * key that omitted the workspace would leak one workspace's layout into
 * another's run.
 */
export function usePlotLayout(
  runId: string,
  variables: readonly RunDataVariable[]
): PlotLayoutControls {
  const { principal } = useCurrentUser();
  const workspaceId = principal?.active_workspace?.id ?? null;
  const storageKey = workspaceId ? `${STORAGE_PREFIX}.${workspaceId}.${runId}` : null;
  const [stored, setStored] = useState<PlotLayout | null>(null);

  useEffect(() => {
    if (!storageKey) {
      setStored(null);
      return;
    }

    let raw: string | null = null;
    try {
      raw = localStorage.getItem(storageKey);
    } catch (error) {
      logError(error, { storageKey, operation: 'readPlotLayout' });
    }
    if (!raw) {
      setStored(null);
      return;
    }

    try {
      const parsed = PlotLayoutSchema.safeParse(JSON.parse(raw));
      if (parsed.success) setStored(parsed.data);
      else {
        // Corrupt or from a shape this version no longer understands: the auto
        // layout is the honest fallback, and the next edit overwrites the entry.
        logError(parsed.error, { storageKey, operation: 'parsePlotLayout' });
        setStored(null);
      }
    } catch (error) {
      logError(error, { storageKey, operation: 'parsePlotLayout' });
      setStored(null);
    }
  }, [storageKey]);

  const layout = useMemo(
    () => (stored ? reconcile(stored, variables) : defaultAxisAssignment(variables)),
    [stored, variables]
  );

  const commit = useCallback(
    (next: PlotLayout) => {
      setStored(next);
      if (!storageKey) return;
      try {
        localStorage.setItem(storageKey, JSON.stringify(next));
      } catch (error) {
        // A full or blocked store costs the user the memory, not the edit.
        logError(error, { storageKey, operation: 'writePlotLayout' });
      }
    },
    [storageKey]
  );

  const setAxis = useCallback(
    (variableName: string, axisId: AxisId | null) => {
      if (axisId === null) {
        if (layout.hidden.includes(variableName)) return;
        commit({ ...layout, hidden: [...layout.hidden, variableName] });
        return;
      }
      commit({
        ...withVariableOnAxis(layout, variables, variableName, axisId),
        hidden: layout.hidden.filter((name) => name !== variableName),
      });
    },
    [commit, layout, variables]
  );

  const toggleVariable = useCallback(
    (variableName: string) => {
      const hidden = layout.hidden.includes(variableName)
        ? layout.hidden.filter((name) => name !== variableName)
        : [...layout.hidden, variableName];
      commit({ ...layout, hidden });
    },
    [commit, layout]
  );

  const resetToAuto = useCallback(() => {
    setStored(null);
    if (!storageKey) return;
    try {
      localStorage.removeItem(storageKey);
    } catch (error) {
      logError(error, { storageKey, operation: 'clearPlotLayout' });
    }
  }, [storageKey]);

  return { layout, setAxis, toggleVariable, resetToAuto, isCustom: stored !== null };
}
