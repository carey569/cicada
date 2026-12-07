export interface UserMessageProps {
  text: string;
}

/** 用户消息气泡（靠右）。 */
export function UserMessage({ text }: UserMessageProps) {
  return (
    <div className="flex justify-end">
      <p className="max-w-[85%] rounded-lg rounded-br-sm bg-primary px-3 py-2 whitespace-pre-wrap break-words text-on-primary">
        {text}
      </p>
    </div>
  );
}
