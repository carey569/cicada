import { useRef, type ChangeEvent, type KeyboardEvent } from 'react';
import { Button } from '../../../shared/ui/Button';
import { Icon } from '../../../shared/ui/Icon';
import type { UseRecorder } from '../hooks/useRecorder';
import { isSingleLink } from '../lib/detect-link';
import { RecordButton } from './RecordButton';
import { RecordingBar } from './RecordingBar';

export interface CaptureComposerProps {
  text: string;
  onTextChange: (text: string) => void;
  onSave: () => void;
  recorder: UseRecorder;
  onRecordDone: () => void;
  onRecordCancel: () => void;
  /** 选中的照片或文件（选文件时可以多选） */
  onFilesChosen: (files: File[]) => void;
}

const MIN_ROWS = 3;
const MAX_ROWS = 8;
const FILE_ACCEPT = 'image/*,audio/*,application/pdf,.docx,text/plain,text/markdown,.md';

/** 「记」页输入区：自动增高的输入框、链接提示、点击录音、拍照、选文件（可多选）、保存。 */
export function CaptureComposer({
  text,
  onTextChange,
  onSave,
  recorder,
  onRecordDone,
  onRecordCancel,
  onFilesChosen,
}: CaptureComposerProps) {
  const cameraRef = useRef<HTMLInputElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const preparing = recorder.state.status === 'requesting';
  // 等权限和录音中都算：这时只显示录音条，保证随时能停下来
  const recording = preparing || recorder.state.status === 'recording';

  // 输入框随内容增高，最多约 8 行后内部滚动：支持 field-sizing 的浏览器按内容撑开，其它按行数估算
  const rows = Math.min(MAX_ROWS, Math.max(MIN_ROWS, text.split('\n').length));

  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>): void => {
    // 桌面端 Ctrl/⌘ + Enter 保存；移动端回车换行，点「保存」提交
    if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      onSave();
    }
  };

  const handleFiles = (event: ChangeEvent<HTMLInputElement>): void => {
    const files = Array.from(event.target.files ?? []);
    // 先取出文件再清空，选同一个文件也能再次触发
    event.target.value = '';
    if (files.length > 0) onFilesChosen(files);
  };

  let notice: string | undefined;
  if (recorder.state.status === 'denied') notice = '请在系统设置里允许 Cicada 使用麦克风';
  else if (recorder.state.status === 'error') notice = recorder.state.message;

  return (
    <div className="flex flex-col gap-2 border-b border-border px-4 py-3">
      <label htmlFor="capture-input" className="sr-only">
        记录内容
      </label>
      <textarea
        id="capture-input"
        value={text}
        onChange={(event) => onTextChange(event.target.value)}
        onKeyDown={handleKeyDown}
        placeholder="想到什么，写下来…"
        rows={rows}
        className="field-sizing-content max-h-56 min-h-24 resize-none overflow-y-auto rounded-md border border-border bg-surface px-3 py-2"
      />
      {isSingleLink(text) && (
        <p className="flex items-center gap-1 text-sm text-muted">
          <Icon name="link" className="size-4" />
          将保存为链接
        </p>
      )}
      {notice !== undefined && (
        <p role="alert" className="text-sm text-warning">
          {notice}
        </p>
      )}
      {recording ? (
        <RecordingBar
          preparing={preparing}
          elapsedMs={recorder.elapsedMs}
          onCancel={onRecordCancel}
          onDone={onRecordDone}
        />
      ) : (
        <div className="flex items-center gap-2">
          <RecordButton onStart={() => void recorder.start()} />
          <Button
            variant="secondary"
            size="icon"
            aria-label="拍照"
            disabled={recording}
            onClick={() => cameraRef.current?.click()}
          >
            <Icon name="camera" />
          </Button>
          <Button
            variant="secondary"
            size="icon"
            aria-label="添加文件"
            disabled={recording}
            onClick={() => fileRef.current?.click()}
          >
            <Icon name="paperclip" />
          </Button>
          <Button variant="primary" onClick={onSave} disabled={text.trim() === '' || recording}>
            保存
          </Button>
        </div>
      )}
      <input
        ref={cameraRef}
        type="file"
        accept="image/*"
        capture="environment"
        onChange={handleFiles}
        className="hidden"
        tabIndex={-1}
        aria-hidden="true"
      />
      <input
        ref={fileRef}
        type="file"
        accept={FILE_ACCEPT}
        multiple
        onChange={handleFiles}
        className="hidden"
        tabIndex={-1}
        aria-hidden="true"
      />
    </div>
  );
}
