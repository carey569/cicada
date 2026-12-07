import { useState } from 'react';
import { useLocation, useNavigate, useParams } from 'react-router';
import { errorCode, toUserMessage } from '../../../shared/api/errors';
import { showToast } from '../../../shared/lib/toast';
import { BottomSheet } from '../../../shared/ui/BottomSheet';
import { Button } from '../../../shared/ui/Button';
import { ConfirmDialog } from '../../../shared/ui/ConfirmDialog';
import { ErrorState } from '../../../shared/ui/ErrorState';
import { Icon } from '../../../shared/ui/Icon';
import { PageHeader } from '../../../shared/ui/PageHeader';
import { Skeleton } from '../../../shared/ui/Skeleton';
import { RecordDetailBody } from '../components/RecordDetailBody';
import { useRecord } from '../hooks/useRecord';
import { useDeleteRecord } from '../hooks/useRecordMutations';

/** 记录详情：原文、原文件、AI 摘要，可改标题和标签、删除、重试。 */
export function RecordDetailPage() {
  const { recordId = '' } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const query = useRecord(recordId);
  const [menuOpen, setMenuOpen] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const remove = useDeleteRecord(recordId);

  const handleBack = (): void => {
    // 直接打开详情页（没有站内历史）时回到列表
    if (location.key === 'default') void navigate('/library');
    else void navigate(-1);
  };

  const handleDelete = (): void => {
    remove.mutate(undefined, {
      onSuccess: ({ remindersCancelled }) => {
        setConfirmOpen(false);
        showToast(
          remindersCancelled > 0 ? `已删除，并取消了 ${remindersCancelled} 个提醒` : '已删除',
        );
        void navigate('/library', { replace: true });
      },
      onError: (err) => showToast(toUserMessage(err), 'error'),
    });
  };

  const header = (
    <PageHeader
      title="记录"
      left={
        <Button variant="ghost" size="icon" onClick={handleBack} aria-label="返回">
          <Icon name="back" />
        </Button>
      }
      right={
        query.data && (
          <Button
            variant="ghost"
            size="icon"
            onClick={() => setMenuOpen(true)}
            aria-label="更多操作"
          >
            <Icon name="more" />
          </Button>
        )
      }
    />
  );

  if (query.isPending) {
    return (
      <>
        {header}
        <Skeleton rows={5} />
      </>
    );
  }
  if (query.error !== null) {
    const notFound = errorCode(query.error) === 'RECORD_NOT_FOUND';
    return (
      <>
        {header}
        <ErrorState
          error={query.error}
          onRetry={notFound ? undefined : () => void query.refetch()}
          action={
            notFound && (
              <Button variant="primary" onClick={() => void navigate('/library')}>
                返回列表
              </Button>
            )
          }
        />
      </>
    );
  }

  return (
    <>
      {header}
      <RecordDetailBody record={query.data} />
      <BottomSheet open={menuOpen} title="更多操作" onClose={() => setMenuOpen(false)}>
        <Button
          variant="danger"
          size="lg"
          onClick={() => {
            setMenuOpen(false);
            setConfirmOpen(true);
          }}
        >
          删除这条记录
        </Button>
      </BottomSheet>
      <ConfirmDialog
        open={confirmOpen}
        title="删除这条记录？"
        message="由它识别出、还没触发的提醒会一并取消。"
        confirmLabel="删除"
        danger
        busy={remove.isPending}
        onConfirm={handleDelete}
        onCancel={() => setConfirmOpen(false)}
      />
    </>
  );
}
