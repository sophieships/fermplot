import { useMutation, useQueryClient } from '@tanstack/react-query';
import { metricsAPI, MetricCreateDTO, MetricUpdateDTO } from '@/lib/api/endpoints/metrics';
import { toast } from 'sonner';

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
    onError: () => {
      toast.error('Failed to create metric');
    },
  });

  const updateMutation = useMutation({
    mutationFn: ({ code, data }: { code: string; data: MetricUpdateDTO }) =>
      metricsAPI.update(code, data),
    onSuccess: () => {
      invalidateMetrics();
      toast.success('Metric updated successfully');
    },
    onError: () => {
      toast.error('Failed to update metric');
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (code: string) => metricsAPI.delete(code),
    onSuccess: () => {
      invalidateMetrics();
      toast.success('Metric deleted successfully');
    },
    onError: () => {
      toast.error('Failed to delete metric');
    },
  });

  return {
    create: createMutation,
    update: updateMutation,
    delete: deleteMutation,
    isLoading: createMutation.isPending || updateMutation.isPending || deleteMutation.isPending,
  };
}
