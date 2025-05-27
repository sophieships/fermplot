"use client";

import dynamic from "next/dynamic";
import { BioprocessRow } from "@/app/(dashboard)/analytics/demo-data/types";

// Define the prop types for the wrapper, which should match BioprocessPlotlyChart's props
interface BioprocessPlotlyChartWrapperProps {
  data: BioprocessRow[];
}

const BioprocessPlotlyChart = dynamic(
  () => import("@/features/deprecated/bioprocess-plotly-chart").then((mod) => mod.BioprocessPlotlyChart),
  {
    ssr: false,
  }
);

export function BioprocessPlotlyChartWrapper({ data }: BioprocessPlotlyChartWrapperProps) {
  return <BioprocessPlotlyChart data={data} />;
} 