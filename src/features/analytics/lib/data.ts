import bioprocessDataJson from "@/app/(dashboard)/analytics/demo-data/bioprocess-data.json";
import { BioprocessRow } from "@/app/(dashboard)/analytics/demo-data/types";

export async function fetchBioprocessGridData(): Promise<BioprocessRow[]> {
  // Add artificial delay to test Suspense behavior
  //await new Promise(resolve => setTimeout(resolve, 4000)); // 4 second delay
  return bioprocessDataJson as BioprocessRow[];
}

export async function fetchBioprocessChartData(): Promise<BioprocessRow[]> {
  // Add artificial delay to test Suspense behavior
  //await new Promise(resolve => setTimeout(resolve, 4000)); // 4 second delay
  return bioprocessDataJson as BioprocessRow[];
} 