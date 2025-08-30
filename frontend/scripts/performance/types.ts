export interface PerformanceMetrics {
  domContentLoaded: number;
  loadComplete: number;
  firstPaint: number;
  firstContentfulPaint: number;
}

export interface PageTestResult {
  url: string;
  totalLoadTime: number;
  error?: string;
}

export interface PageTestResultWithMetrics extends PageTestResult {
  domContentLoaded: number;
  loadComplete: number;
  firstPaint: number;
  firstContentfulPaint: number;
}

export interface PerformanceDifference {
  absolute: number;
  percent: string;
  formatted: string;
}

export interface PageComparison {
  page: string;
  before: number;
  after: number;
  difference: PerformanceDifference;
}

export interface PerformanceComparisonSummary {
  totalBefore: number;
  totalAfter: number;
  totalDifference: PerformanceDifference;
  averageBefore: number;
  averageAfter: number;
  averageDifference: PerformanceDifference;
  pagesWithRegression: number;
  pagesWithImprovement: number;
  totalPages: number;
}

export interface PerformanceComparisonData {
  summary: PerformanceComparisonSummary;
  pageComparisons: PageComparison[];
  worstRegression: PageComparison;
  bestImprovement: PageComparison;
} 