import { NavLink } from 'react-router';
import { Icon, type IconName } from '../../shared/ui/Icon';

interface Tab {
  to: string;
  label: string;
  icon: IconName;
  end: boolean;
}

const TABS: readonly Tab[] = [
  { to: '/', label: '记', icon: 'pen', end: true },
  { to: '/chat', label: '问', icon: 'chat', end: false },
  { to: '/reminders', label: '提醒', icon: 'bell', end: false },
  { to: '/library', label: '库', icon: 'library', end: false },
  { to: '/settings', label: '我', icon: 'user', end: false },
];

/** 底部五个标签。按路径前缀高亮（/ 只在精确匹配时高亮），当前项带 aria-current="page"。 */
export function AppTabBar() {
  return (
    <nav
      aria-label="主导航"
      className="shrink-0 border-t border-border bg-surface pb-[env(safe-area-inset-bottom)]"
    >
      <ul className="mx-auto flex h-tabbar max-w-content">
        {TABS.map((tab) => (
          <li key={tab.to} className="flex-1">
            <NavLink
              to={tab.to}
              end={tab.end}
              className={({ isActive }) =>
                `flex h-full flex-col items-center justify-center gap-0.5 text-xs ${isActive ? 'font-semibold text-primary' : 'text-muted'}`
              }
            >
              <Icon name={tab.icon} className="size-6" />
              {tab.label}
            </NavLink>
          </li>
        ))}
      </ul>
    </nav>
  );
}
