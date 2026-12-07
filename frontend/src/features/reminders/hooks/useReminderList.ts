import { useQuery } from '@tanstack/react-query';
import { fetchReminders } from '../api';
import type { Reminder, ReminderGroup } from '../model';

const MAX_PAGE_SIZE = 100;
const HISTORY_PAGE_SIZE = 20;

function useGroup(group: ReminderGroup, pageSize: number) {
  return useQuery({
    queryKey: ['reminders', 'list', { group, pageSize }],
    queryFn: ({ signal }) => fetchReminders({ group, pageSize }, signal),
  });
}

export interface ReminderSections {
  /** 已推送、等你处理 */
  fired: Reminder[];
  /** 停机期间错过的 */
  missed: Reminder[];
  /** 单次、还没到点 */
  upcoming: Reminder[];
  /** 重复提醒 */
  recurring: Reminder[];
  /** 已完成 / 已取消（最近的一页） */
  history: Reminder[];
  historyTotal: number;
}

export interface UseReminderList {
  sections: ReminderSections | undefined;
  isPending: boolean;
  error: unknown;
  refetch: () => void;
}

/** 提醒页的分组：待处理 → 已错过 → 即将到来 → 重复 → 已完成。 */
export function useReminderList(): UseReminderList {
  const attention = useGroup('attention', MAX_PAGE_SIZE);
  const upcoming = useGroup('upcoming', MAX_PAGE_SIZE);
  const recurring = useGroup('recurring', MAX_PAGE_SIZE);
  const history = useGroup('history', HISTORY_PAGE_SIZE);
  const queries = [attention, upcoming, recurring, history];
  const error = queries.find((query) => query.error !== null)?.error ?? null;

  let sections: ReminderSections | undefined;
  if (attention.data && upcoming.data && recurring.data && history.data) {
    sections = {
      fired: attention.data.items.filter((r) => r.status !== 'missed'),
      missed: attention.data.items.filter((r) => r.status === 'missed'),
      upcoming: upcoming.data.items,
      recurring: recurring.data.items,
      history: history.data.items,
      historyTotal: history.data.total,
    };
  }

  return {
    sections,
    isPending: queries.some((query) => query.isPending),
    error,
    refetch: () => {
      for (const query of queries) void query.refetch();
    },
  };
}
