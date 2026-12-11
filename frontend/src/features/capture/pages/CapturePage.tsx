import { showToast } from '../../../shared/lib/toast';
import { Icon } from '../../../shared/ui/Icon';
import { PageHeader } from '../../../shared/ui/PageHeader';
import { AttachmentSheet } from '../components/AttachmentSheet';
import { CaptureComposer } from '../components/CaptureComposer';
import { CaptureTimeline } from '../components/CaptureTimeline';
import { useAttachments } from '../hooks/useAttachments';
import { useCaptureActions } from '../hooks/useCaptureActions';
import { useCaptureDraft } from '../hooks/useCaptureDraft';
import { useOfflineQueue } from '../hooks/useOfflineQueue';
import { useRecorder } from '../hooks/useRecorder';

/** 记（默认首页）：输入框、点击录音、拍照 / 选文件（可多选），下方是最近记录时间线。 */
export function CapturePage() {
  const draft = useCaptureDraft();
  const queue = useOfflineQueue();
  const actions = useCaptureActions();
  const recorder = useRecorder({ onAutoStop: (result) => void actions.saveRecording(result) });
  const attachments = useAttachments(actions.saveFile);

  const handleSave = (): void => {
    const text = draft.text;
    void actions.saveText(text).then((ok) => {
      if (ok) draft.clear();
    });
  };

  const handleRecordDone = (): void => {
    void recorder.stop().then((result) => {
      if (result) void actions.saveRecording(result);
      else showToast('录音太短，已丢弃');
    });
  };

  return (
    <>
      <PageHeader
        title="记"
        right={
          queue.items.length > 0 && (
            <span className="flex items-center gap-1 px-2 text-sm text-muted">
              <Icon name="upload" className="size-4" />
              待上传 {queue.items.length}
            </span>
          )
        }
      />
      <CaptureComposer
        text={draft.text}
        onTextChange={draft.setText}
        onSave={handleSave}
        recorder={recorder}
        onRecordDone={handleRecordDone}
        onRecordCancel={() => recorder.cancel()}
        onFilesChosen={attachments.choose}
      />
      <CaptureTimeline />
      <AttachmentSheet
        key={attachments.batchKey}
        items={attachments.items}
        progress={attachments.progress}
        original={attachments.original}
        onOriginalChange={attachments.setOriginal}
        onRemove={attachments.remove}
        onSave={(caption) => void attachments.save(caption)}
        onCancel={attachments.cancel}
      />
    </>
  );
}
