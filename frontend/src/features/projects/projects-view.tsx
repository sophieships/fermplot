'use client';

import { IconFolder } from '@tabler/icons-react';
import { ComingSoon } from '@/components/coming-soon';

export default function ProjectsView() {
  return (
    <ComingSoon
      title="Project Management"
      description="Organize and track your bioprocess projects, group related runs, and manage project milestones."
      icon={IconFolder}
      relatedLink={{
        label: 'View Runs',
        href: '/runs',
      }}
    />
  );
}
