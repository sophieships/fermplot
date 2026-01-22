'use client';

import { IconUsers } from '@tabler/icons-react';
import { ComingSoon } from '@/components/coming-soon';

export default function TeamView() {
  return (
    <ComingSoon
      title="Team Management"
      description="Manage team members, assign roles, and configure collaboration settings for your organization."
      icon={IconUsers}
    />
  );
}
