import { Link } from 'react-router';

/** 404 页面。 */
export function NotFoundPage() {
  return (
    <div className="flex flex-col items-center gap-4 px-6 py-16 text-center">
      <h1 className="text-lg font-semibold">页面不存在</h1>
      <p className="text-muted">链接可能已经失效。</p>
      <Link to="/" className="rounded-md bg-primary px-4 py-2 text-on-primary">
        回到首页
      </Link>
    </div>
  );
}
