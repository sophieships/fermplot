"use client";

import dynamic from "next/dynamic";
import { BioprocessRow } from "../../../app/(dashboard)/analytics/demo-data/bioprocess-data"; // Assuming BioprocessRow is needed for props

// Define the prop types for the wrapper, which should match BioprocessPlotlyChart's props
interface BioprocessPlotlyChartWrapperProps {
  data: BioprocessRow[];
}

const BioprocessPlotlyChart = dynamic(
  () => import("./bioprocess-plotly-chart").then((mod) => mod.BioprocessPlotlyChart),
  {
    ssr: false,
    // You can add a loading component here if needed:
    // loading: () => <p>Loading chart...</p>,
  }
);

export function BioprocessPlotlyChartWrapper({ data }: BioprocessPlotlyChartWrapperProps) {
  return <BioprocessPlotlyChart data={data} />;
} 