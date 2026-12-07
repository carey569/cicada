import { config } from '../../../shared/config';
import { Button } from '../../../shared/ui/Button';
import { useCheckForUpdate } from '../hooks/useCheckForUpdate';

/** 版本号与「检查更新」。 */
export function AppVersion() {
  const { check, isChecking } = useCheckForUpdate();
  return (
    <div className="flex items-center justify-between">
      <span>版本 {config.appVersion}</span>
      <Button size="sm" onClick={check} disabled={isChecking}>
        {isChecking ? '检查中…' : '检查更新'}
      </Button>
    </div>
  );
}
