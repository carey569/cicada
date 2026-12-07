import { useState, type FormEvent } from 'react';
import { Button } from '../../../shared/ui/Button';
import { parseTags } from '../lib/tags';

export interface TagEditorProps {
  tags: string[];
  isSaving: boolean;
  onSave: (tags: string[]) => void;
}

/** 标签显示与编辑。 */
export function TagEditor({ tags, isSaving, onSave }: TagEditorProps) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');

  const handleEdit = (): void => {
    setDraft(tags.map((tag) => `#${tag}`).join(' '));
    setEditing(true);
  };

  const handleSubmit = (event: FormEvent): void => {
    event.preventDefault();
    onSave(parseTags(draft));
    setEditing(false);
  };

  if (editing) {
    return (
      <form onSubmit={handleSubmit} className="flex flex-col gap-2">
        <label className="flex flex-col gap-1 text-sm">
          <span className="text-muted">标签（空格或逗号分隔）</span>
          <input
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            className="min-h-touch rounded-sm border border-border bg-surface px-3"
          />
        </label>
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
    <div className="flex flex-wrap items-center gap-1">
      {tags.length === 0 && <span className="text-sm text-muted">没有标签</span>}
      {tags.map((tag) => (
        <span key={tag} className="rounded-full bg-primary-soft px-2 py-0.5 text-sm text-primary">
          #{tag}
        </span>
      ))}
      <Button variant="ghost" size="sm" onClick={handleEdit} aria-label="编辑标签">
        编辑
      </Button>
    </div>
  );
}
