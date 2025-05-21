"use client";

import dynamic from "next/dynamic";

// Define the prop types for the wrapper, which should match PlotlyChart's props
interface PlotlyData {
  category: string;
  value1: number;
  value2: number;
  text1: string;
  text2: string;
}

interface PlotlyChartWrapperProps {
  data: PlotlyData[];
}

const PlotlyChart = dynamic(
  () => import("./plotly-chart").then((mod) => mod.PlotlyChart),
  {
    ssr: false,
  }
);

export function PlotlyChartWrapper({ data }: PlotlyChartWrapperProps) {
  return <PlotlyChart data={data} />;
} 