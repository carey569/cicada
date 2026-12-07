import { isProcessing, type RecordItem } from '../model';

export const PROCESSING_REFETCH_MS = 3000;

/**
 * 有记录在处理时每 3 秒刷新一次，全部处理完立即停止（共用约定第 11 节第 2 条）。
 * 页面在后台时由 TanStack Query 暂停（refetchIntervalInBackground 默认关闭）。
 */
export function processingRefetchInterval(
  records: ReadonlyArray<Pick<RecordItem, 'status'>>,
): number | false {
  return records.some((record) => isProcessing(record.status)) ? PROCESSING_REFETCH_MS : false;
}
