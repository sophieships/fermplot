import bioprocessDataJson from "@/app/(dashboard)/analytics/demo-data/bioprocess-data.json";
import { BioprocessRow } from "@/app/(dashboard)/analytics/demo-data/types";
// import { NetworkError } from "@/lib/error-utils";

export async function fetchBioprocessGridData(): Promise<BioprocessRow[]> {
  try {
    // Add artificial delay to test Suspense behavior
    //await new Promise(resolve => setTimeout(resolve, 4000)); // 4 second delay
    
    // Simulate random errors for testing (uncomment to test)
    // if (Math.random() > 0.7) {
    //   throw new NetworkError('Failed to fetch bioprocess grid data');
    // }
    
    if (!bioprocessDataJson || !Array.isArray(bioprocessDataJson)) {
      throw new Error('Invalid bioprocess data format');
    }
    
    return bioprocessDataJson as BioprocessRow[];
  } catch (error) {
    console.error('Error fetching bioprocess grid data:', error);
    throw error;
  }
}

export async function fetchBioprocessChartData(): Promise<BioprocessRow[]> {
  try {
    // Add artificial delay to test Suspense behavior
    //await new Promise(resolve => setTimeout(resolve, 4000)); // 4 second delay
    
    // Simulate random errors for testing (uncomment to test)
    // if (Math.random() > 0.7) {
    //   throw new NetworkError('Failed to fetch bioprocess chart data');
    // }
    
    if (!bioprocessDataJson || !Array.isArray(bioprocessDataJson)) {
      throw new Error('Invalid bioprocess data format');
    }
    
    return bioprocessDataJson as BioprocessRow[];
  } catch (error) {
    console.error('Error fetching bioprocess chart data:', error);
    throw error;
  }
} 