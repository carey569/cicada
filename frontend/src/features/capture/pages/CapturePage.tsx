import { useState } from 'react';
import { Icon } from '../../../shared/ui/Icon';
import { PageHeader } from '../../../shared/ui/PageHeader';
import { AttachmentSheet } from '../components/AttachmentSheet';
import { CaptureComposer } from '../components/CaptureComposer';
import { CaptureTimeline } from '../components/CaptureTimeline';
import { useCaptureActions } from '../hooks/useCaptureActions';
import { useCaptureDraft } from '../hooks/useCaptureDraft';
import { useOfflineQueue } from '../hooks/useOfflineQueue';
import { useRecorder } from '../hooks/useRecorder';

interface Attachment {
  file: File;
  previewUrl: string | undefined;
}

/** 记（默认首页）：输入框、按住说话、拍照 / 选文件，下方是最近记录时间线。 */
export function CapturePage() {
  const draft = useCaptureDraft();
  const queue = useOfflineQueue();
  const actions = useCaptureActions();
  const recorder = useRecorder({ onAutoStop: (result) => void actions.saveRecording(result) });
  const [tapMode, setTapMode] = useState(false);
  const [attachment, setAttachment] = useState<Attachment | undefined>(undefined);
  const [isSavingFile, setIsSavingFile] = useState(false);

  // 录音结束（完成、取消、自动停止、权限被拒）后退出点按模式
  const recorderActive =
    recorder.state.status === 'recording' || recorder.state.status === 'requesting';
  if (tapMode && !recorderActive) setTapMode(false);

  const handleSave = (): void => {
    const text = draft.text;
    void actions.saveText(text).then((ok) => {
      if (ok) draft.clear();
    });
  };

  const handleTapDone = (): void => {
    setTapMode(false);
    void recorder.stop().then((result) => {
      if (result) void actions.saveRecording(result);
    });
  };

  const handleTapCancel = (): void => {
    setTapMode(false);
    recorder.cancel();
  };

  const handleFileChosen = (file: File): void => {
    if (!actions.checkFile(file)) return;
    // 图片预览用的 object URL，关闭面板时回收
    const previewUrl = file.type.startsWith('image/') ? URL.createObjectURL(file) : undefined;
    setAttachment({ file, previewUrl });
  };

  const closeAttachment = (): void => {
    if (attachment?.previewUrl !== undefined) URL.revokeObjectURL(attachment.previewUrl);
    setAttachment(undefined);
  };

  const handleSaveAttachment = (caption: string): void => {
    if (!attachment) return;
    setIsSavingFile(true);
    void actions.saveFile(attachment.file, caption).then((ok) => {
      setIsSavingFile(false);
      if (ok) closeAttachment();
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
        tapMode={tapMode}
        onTapMode={() => setTapMode(true)}
        onTapDone={handleTapDone}
        onTapCancel={handleTapCancel}
        onRecorded={(result) => void actions.saveRecording(result)}
        onFileChosen={handleFileChosen}
      />
      <CaptureTimeline />
      <AttachmentSheet
        file={attachment?.file}
        previewUrl={attachment?.previewUrl}
        isSaving={isSavingFile}
        onSave={handleSaveAttachment}
        onCancel={closeAttachment}
      />
    </>
  );
}
