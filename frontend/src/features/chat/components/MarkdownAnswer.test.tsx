import { screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { renderWithProviders } from '../../../test/render';
import type { Citation } from '../model';
import { MarkdownAnswer } from './MarkdownAnswer';

const citations: Citation[] = [
  {
    recordId: '123',
    kind: 'text',
    title: '周六跑步',
    snippet: '滨江跑了 5 公里',
    createdAt: new Date('2026-12-05T08:00:00Z'),
  },
];

describe('MarkdownAnswer', () => {
  it('回答中的 [#123] 渲染成链接到记录详情的引用标签', async () => {
    renderWithProviders(<MarkdownAnswer text="你上周跑了 1 次 [#123]。" citations={citations} />);
    const chip = await screen.findByRole('link', { name: '引用记录 #123：周六跑步' });
    expect(chip).toHaveAttribute('href', '/library/123');
    expect(chip).toHaveAttribute('title', '周六跑步：滨江跑了 5 公里');
  });

  it('代码块和行内代码里的 [#123] 保持原样', async () => {
    renderWithProviders(
      <MarkdownAnswer text={'`[#123]`\n\n```\nx = [#123]\n```'} citations={citations} />,
    );
    expect(await screen.findByText('[#123]')).toBeInTheDocument();
    expect(screen.getByText('x = [#123]')).toBeInTheDocument();
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
  });

  it('回答里的 HTML 标签按纯文本显示，不执行', async () => {
    const { container } = renderWithProviders(
      <MarkdownAnswer text={'<img src=x onerror="alert(1)"> <b>粗</b>'} citations={[]} />,
    );
    expect(await screen.findByText(/<b>粗<\/b>/)).toBeInTheDocument();
    expect(container.querySelector('img')).toBeNull();
    expect(container.querySelector('b')).toBeNull();
  });

  it('外链在新窗口打开，javascript: 链接被过滤，Markdown 图片不渲染', async () => {
    const { container } = renderWithProviders(
      <MarkdownAnswer
        text={
          '[文档](https://example.com) [坏](javascript:alert(1)) ![x](https://evil.example/?q=1)'
        }
        citations={[]}
      />,
    );
    const link = await screen.findByRole('link', { name: '文档' });
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    expect(screen.getByText('坏').closest('a')?.getAttribute('href') ?? '').not.toContain(
      'javascript',
    );
    expect(container.querySelector('img')).toBeNull();
  });
});
