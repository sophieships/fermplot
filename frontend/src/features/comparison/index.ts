export { ReferenceRuns } from './components/reference-runs';
export const loadSavedTreatmentComparison = () =>
  import('./components/saved-treatment-comparison').then(
    ({ SavedTreatmentComparison }) => SavedTreatmentComparison
  );
