import type { ReactNode } from 'react';
import { Modal } from './Modal';

export interface BottomSheetProps {
  open: boolean;
  title: string;
  onClose: () => void;
  children: ReactNode;
}

/** 底部面板（推迟选项、附件说明、选择时间……）。 */
export function BottomSheet({ open, title, onClose, children }: BottomSheetProps) {
  return (
    <Modal open={open} title={title} onClose={onClose} placement="sheet">
      {children}
    </Modal>
  );
}
