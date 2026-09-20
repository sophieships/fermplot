'use client';

import { IconFolder } from '@tabler/icons-react';
import { ComingSoon } from '@/components/coming-soon';

export default function ProjectsView() {
  return (
    <ComingSoon
      title="Project Management"
      icon={IconFolder}
      relatedLink={{
        label: 'View Runs',
        href: '/runs',
      }}
    />
  );
}
