import { useMutation, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import {
  type MetricCreateDTO,
  type MetricUpdateDTO,
  metricsAPI,
} from '@/lib/api/endpoints/metrics';
import { isAPIError, isNetworkError, isTimeoutError } from '@/lib/api/errors';

function getErrorMessage(error: unknown, action: string): string {
  if (isAPIError(error)) {
    if (error.status === 409) {
      return 'A metric with this code already exists.';
    }
    if (error.status === 401) {
      return 'Your session has expired. Please log in again.';
    }
    if (error.status === 403) {
      return 'Admin access required. Please check your admin token.';
    }
    if (error.status === 404) {
      return 'Metric not found. It may have been deleted.';
    }
    if (error.status === 422) {
      const detail = (error.body as { detail?: string })?.detail;
      return detail || `Invalid data. Please check your inputs.`;
    }
  }
  if (isNetworkError(error)) {
    return 'Network error. Please check your connection.';
  }
  if (isTimeoutError(error)) {
    return 'Request timed out. Please try again.';
  }
  return `Failed to ${action} metric.`;
}

export function useMetricMutations() {
  const queryClient = useQueryClient();

  const invalidateMetrics = () => {
    queryClient.invalidateQueries({ queryKey: ['metrics'] });
    queryClient.invalidateQueries({ queryKey: ['metric'] });
  };

  const createMutation = useMutation({
    mutationFn: (data: MetricCreateDTO) => metricsAPI.create(data),
    onSuccess: () => {
      invalidateMetrics();
      toast.success('Metric created successfully');
    },
    onError: (error: Error) => {
      toast.error(getErrorMessage(error, 'create'));
    },
  });

  const updateMutation = useMutation({
    mutationFn: ({ code, data }: { code: string; data: MetricUpdateDTO }) =>
      metricsAPI.update(code, data),
    onSuccess: () => {
      invalidateMetrics();
      toast.success('Metric updated successfully');
    },
    onError: (error: Error) => {
      toast.error(getErrorMessage(error, 'update'));
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (code: string) => metricsAPI.delete(code),
    onSuccess: () => {
      invalidateMetrics();
      toast.success('Metric deleted successfully');
    },
    onError: (error: Error) => {
      toast.error(getErrorMessage(error, 'delete'));
    },
  });

  const reviewMutation = useMutation({
    mutationFn: (code: string) => metricsAPI.review(code),
    onSuccess: () => {
      invalidateMetrics();
      toast.success('Metric marked as reviewed');
    },
    onError: (error: Error) => {
      toast.error(getErrorMessage(error, 'review'));
    },
  });

  return {
    create: createMutation,
    update: updateMutation,
    delete: deleteMutation,
    review: reviewMutation,
    isLoading:
      createMutation.isPending ||
      updateMutation.isPending ||
      deleteMutation.isPending ||
      reviewMutation.isPending,
  };
}
