import { useQuery } from '@tanstack/react-query';
import { uploadRefusal } from '@/features/upload/hooks/use-plain-upload';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import type { SourceProfileReceipt } from '@/lib/api/endpoints/source-profiles';
import { sourceProfilesAPI } from '@/lib/api/endpoints/source-profiles';
import { useCurrentUser } from '@/providers/auth-provider';

export function useSourceProfile(profileId: string) {
  const { scopeKey, isSwitching } = useCurrentUser();
  return useQuery({
    queryKey: ['source-profiles', scopeKey, profileId],
    enabled: !isSwitching,
    queryFn: ({ signal }) => sourceProfilesAPI.get(profileId, { signal }),
    retry: false,
  });
}

export function useRetireProfile(profileId: string) {
  const { scopeKey } = useCurrentUser();
  const command = useReceiptCommand<SourceProfileReceipt>({
    invalidate: [['source-profiles', scopeKey]],
    refusal: uploadRefusal('retireSourceProfile'),
  });
  return {
    retire: () =>
      command.run(commandSignature('source_profiles.retire', [profileId]), (key) =>
        sourceProfilesAPI.retire(profileId, key)
      ),
    busy: command.busy,
    error: command.error,
  };
}
