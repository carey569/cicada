import { LoginForm } from '../components/LoginForm';
import { useLogin } from '../hooks/useLogin';

/** 登录页。 */
export function LoginPage() {
  const { submit, isPending, error } = useLogin();
  return (
    <main className="flex min-h-dvh flex-col items-center justify-center px-6 pt-[env(safe-area-inset-top)]">
      <div className="flex w-full max-w-sm flex-col items-center gap-8">
        <div className="flex flex-col items-center gap-3">
          <img src="/favicon.svg" alt="" className="size-16" />
          <h1 className="text-2xl font-semibold">Cicada</h1>
        </div>
        <LoginForm isPending={isPending} error={error} onSubmit={submit} />
      </div>
    </main>
  );
}
