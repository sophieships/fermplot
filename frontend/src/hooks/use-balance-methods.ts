import { useQuery } from '@tanstack/react-query';
import { type BalanceMethodOption, balanceMethodsAPI } from '@/lib/api/endpoints/balance-methods';
import { retryUnlessRefused } from '@/lib/query-client';
import { useCurrentUser } from '@/providers/auth-provider';

const authorableFamilies: readonly BalanceMethodOption['family'][] = [
  'amount',
  'productivity',
  'closure',
  'mass_closure',
];

export function useBalanceMethods(enabled: boolean) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: ['balance-methods', scopeKey],
    queryFn: ({ signal }) => balanceMethodsAPI.list({ signal }),
    select: (data) => ({
      ...data,
      methods: data.methods.filter((option) => authorableFamilies.includes(option.family)),
    }),
    enabled,
    retry: retryUnlessRefused,
    staleTime: Infinity,
  });
}
