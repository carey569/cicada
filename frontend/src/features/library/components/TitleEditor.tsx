import { useState, type FormEvent } from 'react';
import { Button } from '../../../shared/ui/Button';

export interface TitleEditorProps {
  title: string;
  isSaving: boolean;
  onSave: (title: string) => void;
  /** 最多多少字，默认 200（记录标题）；相册标题是 30 */
  maxLength?: number;
}

/** 标题显示与编辑。 */
export function TitleEditor({ title, isSaving, onSave, maxLength = 200 }: TitleEditorProps) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(title);

  const handleSubmit = (event: FormEvent): void => {
    event.preventDefault();
    const value = draft.trim();
    if (value !== '' && value !== title) onSave(value);
    setEditing(false);
  };

  if (editing) {
    return (
      <form onSubmit={handleSubmit} className="flex flex-col gap-2">
        <label className="sr-only" htmlFor="record-title">
          标题
        </label>
        <input
          id="record-title"
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          maxLength={maxLength}
          className="min-h-touch rounded-sm border border-border bg-surface px-3 text-lg"
        />
        <div className="flex gap-2">
          <Button type="submit" variant="primary" size="sm" disabled={isSaving}>
            保存
          </Button>
          <Button variant="ghost" size="sm" onClick={() => setEditing(false)}>
            取消
          </Button>
        </div>
      </form>
    );
  }

  return (
    <div className="flex items-start gap-2">
      <h2 className="min-w-0 flex-1 text-lg font-semibold break-words">{title}</h2>
      <Button
        variant="ghost"
        size="sm"
        onClick={() => {
          setDraft(title);
          setEditing(true);
        }}
        aria-label="编辑标题"
      >
        编辑
      </Button>
    </div>
  );
}
