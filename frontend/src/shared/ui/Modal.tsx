import { useEffect, useId, useRef, type ReactNode } from 'react';
import { createPortal } from 'react-dom';

export interface ModalProps {
  open: boolean;
  title: string;
  onClose: () => void;
  children: ReactNode;
  /** sheet：从底部弹出；dialog：居中；drawer：从左侧滑出 */
  placement?: 'sheet' | 'dialog' | 'drawer';
  role?: 'dialog' | 'alertdialog';
}

const PANEL_CLASSES: Readonly<Record<NonNullable<ModalProps['placement']>, string>> = {
  sheet: 'mt-auto w-full max-w-content rounded-t-lg pb-[calc(env(safe-area-inset-bottom)+1rem)]',
  dialog: 'm-auto w-[min(92vw,24rem)] rounded-lg pb-4',
  drawer:
    'mr-auto h-full max-h-none w-[min(85vw,22rem)] pt-[calc(env(safe-area-inset-top)+1rem)] pb-[calc(env(safe-area-inset-bottom)+1rem)]',
};

const FOCUSABLE =
  'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

/**
 * 模态层：打开时焦点移入，Tab 在内部循环，Esc 和点遮罩关闭，关闭后焦点回到触发按钮。
 * 不用原生 <dialog>：测试环境（jsdom）不支持 showModal。
 */
export function Modal({
  open,
  title,
  onClose,
  children,
  placement = 'sheet',
  role = 'dialog',
}: ModalProps) {
  const titleId = useId();
  const panelRef = useRef<HTMLDivElement>(null);
  const onCloseRef = useRef(onClose);

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    if (!open) return undefined;
    const previous = document.activeElement;
    const panel = panelRef.current;
    const first = panel?.querySelector<HTMLElement>(FOCUSABLE);
    (first ?? panel)?.focus();

    const onKeyDown = (event: KeyboardEvent): void => {
      if (event.key === 'Escape') {
        event.stopPropagation();
        onCloseRef.current();
        return;
      }
      if (event.key !== 'Tab' || !panel) return;
      const items = Array.from(panel.querySelectorAll<HTMLElement>(FOCUSABLE));
      const head = items[0];
      const tail = items[items.length - 1];
      if (!head || !tail) return;
      if (event.shiftKey && document.activeElement === head) {
        event.preventDefault();
        tail.focus();
      } else if (!event.shiftKey && document.activeElement === tail) {
        event.preventDefault();
        head.focus();
      }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      if (previous instanceof HTMLElement) previous.focus();
    };
  }, [open]);

  if (!open) return null;

  const panelClass = PANEL_CLASSES[placement];

  return createPortal(
    <div className={`fixed inset-0 z-50 flex ${placement === 'drawer' ? '' : 'justify-center'}`}>
      <div aria-hidden="true" className="absolute inset-0 bg-overlay" onClick={onClose} />
      <div
        ref={panelRef}
        role={role}
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className={`relative flex max-h-[90dvh] flex-col overflow-y-auto bg-surface px-4 pt-4 shadow-xl ${panelClass}`}
      >
        <h2 id={titleId} className="mb-3 text-base font-semibold">
          {title}
        </h2>
        {children}
      </div>
    </div>,
    document.body,
  );
}
