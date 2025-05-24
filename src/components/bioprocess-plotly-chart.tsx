"use client";

import Plot from "react-plotly.js";
import "plotly.js-dist-min";
import { Data, Layout } from "plotly.js";
import { useTheme } from 'next-themes';
import { BioprocessRow } from "../app/bioprocess-data";

interface BioprocessPlotlyChartProps {
  data: BioprocessRow[];
}

export function BioprocessPlotlyChart({ data }: BioprocessPlotlyChartProps) {
  const { resolvedTheme } = useTheme();
  
  const batchIds = data.map(d => d.batchId);
  const yields = data.map(d => d.finalProductYield);
  const densities = data.map(d => d.peakCellDensity);
  const yieldTexts = data.map(d => `Batch: ${d.batchId}<br>Yield: ${d.finalProductYield} g/L`);
  const densityTexts = data.map(d => `Batch: ${d.batchId}<br>Density: ${d.peakCellDensity} OD600`);

  // Theme-aware colors
  const isDark = resolvedTheme === 'dark';
  const backgroundColor = isDark ? '#0a0a0a' : '#ffffff';
  const textColor = isDark ? '#e5e5e5' : '#171717';
  const gridColor = isDark ? '#262626' : '#e5e5e5';
  const primaryColor = isDark ? '#3b82f6' : '#2563eb';
  const secondaryColor = isDark ? '#10b981' : '#059669';

  const trace1: Data = {
    x: batchIds,
    y: yields,
    text: yieldTexts,
    name: "Final Product Yield (g/L)",
    type: "bar",
    hoverinfo: "text",
    marker: {
      color: primaryColor,
    },
  };

  const trace2: Data = {
    x: batchIds,
    y: densities,
    text: densityTexts,
    name: "Peak Cell Density (OD600)",
    type: "bar",
    hoverinfo: "text",
    marker: {
      color: secondaryColor,
    },
  };

  const layout: Partial<Layout> = {
    title: { 
      text: "Bioprocess Batch Comparison",
      font: { color: textColor }
    },
    barmode: "group" as const,
    autosize: true,
    paper_bgcolor: backgroundColor,
    plot_bgcolor: backgroundColor,
    font: { color: textColor },
    yaxis: { 
      title: { text: 'Value', font: { color: textColor } },
      tickfont: { color: textColor },
      gridcolor: gridColor,
    },
    xaxis: { 
      title: { text: 'Batch ID', font: { color: textColor } },
      tickfont: { color: textColor },
      gridcolor: gridColor,
    },
    legend: {
      font: { color: textColor },
    },
  };

  return (
    <Plot
      data={[trace1, trace2]}
      layout={layout}
      useResizeHandler
      className="h-full w-full"
    />
  );
}
