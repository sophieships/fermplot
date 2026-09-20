'use client';

import { IconFlask2 } from '@tabler/icons-react';
import { ComingSoon } from '@/components/coming-soon';

export default function EquipmentView() {
  return (
    <ComingSoon
      title="Equipment Management"
      icon={IconFlask2}
      relatedLink={{
        label: 'View Runs',
        href: '/runs',
      }}
    />
  );
}
