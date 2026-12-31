import { useMutation, useQueryClient } from '@tanstack/react-query';
import {
  type MetricCreateDTO,
  type MetricUpdateDTO,
  metricsAPI,
} from '@/lib/api/endpoints/metrics';
import { isAPIError, isNetworkError, isTimeoutError } from '@/lib/api/errors';
import { problemCode, SHARED_REFUSALS } from '@/lib/api/problem';
import { getApiErrorMessage } from '@/lib/error-utils';
import { toast } from '@/lib/toast';

function getErrorMessage(error: unknown, action: string): string {
  if (isAPIError(error)) {
    const code = problemCode(error.body);
    const shared = code === null ? undefined : SHARED_REFUSALS[code];
    if (shared) return shared;
    switch (error.status) {
      case 401:
        return 'Your session has expired. Please log in again.';
      case 403:
        return 'Only a platform administrator can change metrics.';
      case 404:
        return 'Metric not found. It may have been deleted.';
      case 409:
        return action === 'create'
          ? 'A metric with this code already exists.'
          : getApiErrorMessage(error);
      case 422:
        return getApiErrorMessage(error);
    }
  }
  if (isNetworkError(error)) return 'Network error. Please check your connection.';
  if (isTimeoutError(error)) return 'Request timed out. Please try again.';
  return `Failed to ${action} metric.`;
}

export function useMetricMutations(onSaved?: () => void) {
  const queryClient = useQueryClient();

  const invalidateMetrics = () => {
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ['metrics'] }),
      queryClient.invalidateQueries({ queryKey: ['metric'] }),
    ]).catch((failure: unknown) => toast.error(getApiErrorMessage(failure)));
  };

  const completeSave = (message: string) => {
    invalidateMetrics();
    toast.success(message);
    onSaved?.();
  };

  const createMutation = useMutation({
    mutationFn: (data: MetricCreateDTO) => metricsAPI.create(data),
    onSuccess: () => completeSave('Metric created successfully'),
    onError: (error: Error) => toast.error(getErrorMessage(error, 'create')),
  });

  const updateMutation = useMutation({
    mutationFn: ({ code, data }: { code: string; data: MetricUpdateDTO }) =>
      metricsAPI.update(code, data),
    onSuccess: () => completeSave('Metric updated successfully'),
    onError: (error: Error) => toast.error(getErrorMessage(error, 'update')),
  });

  const deleteMutation = useMutation({
    mutationFn: (code: string) => metricsAPI.delete(code),
    onSuccess: () => {
      invalidateMetrics();
      toast.success('Metric deleted successfully');
    },
    onError: (error: Error) => toast.error(getErrorMessage(error, 'delete')),
  });

  const reviewMutation = useMutation({
    mutationFn: (code: string) => metricsAPI.review(code),
    onSuccess: () => {
      invalidateMetrics();
      toast.success('Metric marked as reviewed');
    },
    onError: (error: Error) => toast.error(getErrorMessage(error, 'review')),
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
