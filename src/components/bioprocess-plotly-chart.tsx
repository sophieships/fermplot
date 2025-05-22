"use client";

import Plot from "react-plotly.js";
import "plotly.js-dist-min";
import { Data } from "plotly.js";
import { BioprocessRow } from "../app/bioprocess-data";

interface BioprocessPlotlyChartProps {
  data: BioprocessRow[];
}

export function BioprocessPlotlyChart({ data }: BioprocessPlotlyChartProps) {
  const batchIds = data.map(d => d.batchId);
  const yields = data.map(d => d.finalProductYield);
  const densities = data.map(d => d.peakCellDensity);
  const yieldTexts = data.map(d => `Batch: ${d.batchId}<br>Yield: ${d.finalProductYield} g/L`);
  const densityTexts = data.map(d => `Batch: ${d.batchId}<br>Density: ${d.peakCellDensity} OD600`);

  const trace1: Data = {
    x: batchIds,
    y: yields,
    text: yieldTexts,
    name: "Final Product Yield (g/L)",
    type: "bar",
    hoverinfo: "text",
  };

  const trace2: Data = {
    x: batchIds,
    y: densities,
    text: densityTexts,
    name: "Peak Cell Density (OD600)",
    type: "bar",
    hoverinfo: "text",
  };

  return (
    <Plot
      data={[trace1, trace2]}
      layout={{
        title: { text: "Bioprocess Batch Comparison" },
        barmode: "group" as const,
        autosize: true,
        yaxis: { title: { text: 'Value' } },
        xaxis: { title: { text: 'Batch ID' } }
      }}
      useResizeHandler
      className="h-full w-full"
    />
  );
}
