import { useSyncExternalStore } from 'react';
import { getToasts, subscribeToasts, type Toast } from './toast';

/** 当前显示中的轻提示。 */
export function useToasts(): readonly Toast[] {
  return useSyncExternalStore(subscribeToasts, getToasts, getToasts);
}
