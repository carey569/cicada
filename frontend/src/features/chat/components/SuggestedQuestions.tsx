export interface SuggestedQuestionsProps {
  onPick: (question: string) => void;
}

const QUESTIONS = ['我最近记了哪些想法？', '明天早上 8 点提醒我跑步', '帮我总结一下这周的记录'];

/** 空对话时的示例问题，点击即填入输入框。 */
export function SuggestedQuestions({ onPick }: SuggestedQuestionsProps) {
  return (
    <div className="flex flex-col items-center gap-3 px-6 py-10 text-center">
      <p className="text-muted">问点什么吧，比如：</p>
      {QUESTIONS.map((question) => (
        <button
          key={question}
          type="button"
          onClick={() => onPick(question)}
          className="min-h-touch w-full max-w-sm rounded-md border border-border bg-surface px-4 text-left"
        >
          {question}
        </button>
      ))}
    </div>
  );
}
