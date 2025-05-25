"use client";

import dynamic from 'next/dynamic';
import { useTheme } from 'next-themes';
import { useState, useCallback } from 'react';
import { BioprocessRow } from "../../../app/(dashboard)/analytics/demo-data/bioprocess-data";

// Dynamically import only the plot component to reduce initial bundle
const Plot = dynamic(() => import('react-plotly.js'), {
  ssr: false,
  loading: () => (
    <div className="flex items-center justify-center h-96 bg-gray-50 dark:bg-gray-900 rounded-lg border border-gray-200 dark:border-gray-700">
      <div className="flex flex-col items-center space-y-3">
        <div className="w-10 h-10 border-4 border-blue-200 border-t-blue-600 rounded-full animate-spin"></div>
        <div className="text-gray-600 dark:text-gray-400 text-sm font-medium">Loading Plotly...</div>
        <div className="text-gray-500 dark:text-gray-500 text-xs">Setting up interactive visualization</div>
      </div>
    </div>
  ),
});

interface BioprocessPlotlyChartProps {
  data: BioprocessRow[];
}

export function BioprocessPlotlyChart({ data }: BioprocessPlotlyChartProps) {
  const { resolvedTheme } = useTheme();
  const [isRendering, setIsRendering] = useState(true);
  
  const handlePlotReady = useCallback(() => {
    setIsRendering(false);
  }, []);
  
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

  const trace1 = {
    x: batchIds,
    y: yields,
    text: yieldTexts,
    name: "Final Product Yield (g/L)",
    type: "bar" as const,
    hoverinfo: "text" as const,
    marker: {
      color: primaryColor,
    },
  };

  const trace2 = {
    x: batchIds,
    y: densities,
    text: densityTexts,
    name: "Peak Cell Density (OD600)",
    type: "bar" as const,
    hoverinfo: "text" as const,
    marker: {
      color: secondaryColor,
    },
  };

  const layout = {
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
    // Performance optimizations
    margin: { t: 50, r: 20, b: 50, l: 60 }, // Reduce margins for faster layout
    hovermode: 'closest' as const, // Optimize hover performance
  };

  return (
    <div className="h-96 w-full relative">
      {isRendering && (
        <div className="absolute inset-0 bg-gray-50/90 dark:bg-gray-900/90 rounded-lg flex items-center justify-center z-10">
          <div className="flex flex-col items-center space-y-2">
            <div className="w-6 h-6 border-2 border-blue-200 border-t-blue-600 rounded-full animate-spin"></div>
            <div className="text-gray-600 dark:text-gray-400 text-xs">Rendering chart...</div>
          </div>
        </div>
      )}
      <Plot
        data={[trace1, trace2]}
        layout={layout}
        useResizeHandler
        className="h-full w-full"
        config={{
          displayModeBar: false, // Hide toolbar for faster rendering
          responsive: true,
          doubleClick: 'reset', // Optimize double-click behavior
          showTips: false, // Reduce overhead
          toImageButtonOptions: {
            format: 'png',
            filename: 'bioprocess-chart',
            height: 384,
            width: 800,
            scale: 1
          }
        }}
        onInitialized={handlePlotReady}
        onUpdate={handlePlotReady}
      />
    </div>
  );
}
