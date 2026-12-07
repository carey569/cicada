import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { RecordSuggestions } from './RecordSuggestions';

const base = { rrule: undefined, fireAt: new Date('2030-01-02T01:00:00Z') };

describe('RecordSuggestions', () => {
  it('只显示还没采纳的建议，点「设为提醒」把建议 id 交给回调', async () => {
    const onAccept = vi.fn();
    render(
      <RecordSuggestions
        suggestions={[
          { ...base, id: 's1', title: '交季度报告', accepted: false },
          { ...base, id: 's2', title: '已经设过的', accepted: true },
        ]}
        isAccepting={false}
        onAccept={onAccept}
      />,
    );
    expect(screen.getByRole('heading', { name: '识别出的提醒建议' })).toBeInTheDocument();
    expect(screen.getByText(/交季度报告/)).toBeInTheDocument();
    expect(screen.queryByText(/已经设过的/)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: '设为提醒' }));
    expect(onAccept).toHaveBeenCalledWith('s1');
  });

  it('全部采纳后整个区块不显示', () => {
    const { container } = render(
      <RecordSuggestions
        suggestions={[{ ...base, id: 's1', title: '交季度报告', accepted: true }]}
        isAccepting={false}
        onAccept={vi.fn()}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });
});
