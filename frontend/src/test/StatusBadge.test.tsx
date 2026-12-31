import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { EventStatus } from '@/api/types';
import { StatusBadge } from '@/components/ui/StatusBadge';

describe('StatusBadge', () => {
  const cases: [EventStatus, string][] = [
    ['pending', 'Pending'],
    ['delivering', 'Delivering'],
    ['delivered', 'Delivered'],
    ['retrying', 'Retrying'],
    ['dead_letter', 'Dead Letter'],
  ];

  it.each(cases)('renders text label and icon for %s status', (status, expectedLabel) => {
    const { container } = render(<StatusBadge status={status} />);
    expect(screen.getByText(expectedLabel)).toBeInTheDocument();
    expect(container.querySelector('svg')).toBeInTheDocument();
  });
});
