import { Component, type ReactNode } from 'react';

export interface SilentBoundaryProps {
  children: ReactNode;
  /** 出错后网络恢复时调用，由调用方重新加载 */
  onRetry: () => void;
}

interface SilentBoundaryState {
  failed: boolean;
}

/**
 * 不显示任何东西的错误边界：给后台任务用。它们加载失败（例如离线时代码分片拿不到）
 * 不应该让整个页面出错；网络恢复后让调用方重试。
 */
export class SilentBoundary extends Component<SilentBoundaryProps, SilentBoundaryState> {
  override state: SilentBoundaryState = { failed: false };

  static getDerivedStateFromError(): SilentBoundaryState {
    return { failed: true };
  }

  override componentDidMount(): void {
    window.addEventListener('online', this.handleOnline);
  }

  override componentWillUnmount(): void {
    window.removeEventListener('online', this.handleOnline);
  }

  private readonly handleOnline = (): void => {
    if (this.state.failed) this.props.onRetry();
  };

  override render(): ReactNode {
    return this.state.failed ? null : this.props.children;
  }
}
