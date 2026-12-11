import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { dismissToast, getToasts } from '../../../shared/lib/toast';
import {
  MAX_BATCH_FILES,
  MAX_FILE_BYTES,
  ORIGINAL_PHOTOS_KEY,
  useAttachments,
  type SaveFile,
} from './useAttachments';

function photo(name: string, size = 1024): File {
  const file = new File(['x'], name, { type: 'image/jpeg' });
  Object.defineProperty(file, 'size', { value: size });
  return file;
}

function toastMessages(): string[] {
  return getToasts().map((toast) => toast.message);
}

let urlCount = 0;
const revoked: string[] = [];

beforeEach(() => {
  urlCount = 0;
  revoked.length = 0;
  // jsdom 没有 createObjectURL / revokeObjectURL
  Object.defineProperty(URL, 'createObjectURL', {
    configurable: true,
    value: () => `blob:preview-${(urlCount += 1)}`,
  });
  Object.defineProperty(URL, 'revokeObjectURL', {
    configurable: true,
    value: (url: string) => revoked.push(url),
  });
});

afterEach(() => {
  for (const toast of getToasts()) dismissToast(toast.id);
});

describe('useAttachments', () => {
  it('多选的文件逐个保存，每个都带上同一段说明', async () => {
    const saveFile = vi.fn<SaveFile>(() => Promise.resolve(true));
    const { result } = renderHook(() => useAttachments(saveFile));
    const files = [photo('a.jpg'), photo('b.jpg'), photo('c.jpg')];

    act(() => result.current.choose(files));
    expect(result.current.items.map((item) => item.file.name)).toEqual(['a.jpg', 'b.jpg', 'c.jpg']);

    await act(() => result.current.save('出差发票'));
    expect(saveFile.mock.calls).toEqual(
      files.map((file) => [file, '出差发票', { original: false }]),
    );
    expect(result.current.items).toEqual([]);
    expect(result.current.progress).toBeUndefined();
    expect(revoked).toEqual(['blob:preview-1', 'blob:preview-2', 'blob:preview-3']);
  });

  it('中途保存失败就停下，没保存的留着，可以再保存', async () => {
    const saveFile = vi
      .fn<SaveFile>()
      .mockResolvedValueOnce(true)
      .mockResolvedValueOnce(false)
      .mockResolvedValue(true);
    const { result } = renderHook(() => useAttachments(saveFile));
    act(() => result.current.choose([photo('a.jpg'), photo('b.jpg'), photo('c.jpg')]));

    await act(() => result.current.save(''));
    expect(saveFile).toHaveBeenCalledTimes(2);
    expect(result.current.items.map((item) => item.file.name)).toEqual(['b.jpg', 'c.jpg']);
    expect(result.current.progress).toBeUndefined();

    await act(() => result.current.save(''));
    expect(saveFile.mock.calls.map(([file]) => file.name)).toEqual([
      'a.jpg',
      'b.jpg',
      'b.jpg',
      'c.jpg',
    ]);
    expect(result.current.items).toEqual([]);
  });

  it('超过 50 MB 的跳过并提示，其余照常选中', () => {
    const { result } = renderHook(() => useAttachments(vi.fn<SaveFile>()));
    act(() =>
      result.current.choose([
        photo('ok.jpg'),
        photo('big.jpg', MAX_FILE_BYTES + 1),
        photo('ok2.jpg'),
      ]),
    );
    expect(result.current.items.map((item) => item.file.name)).toEqual(['ok.jpg', 'ok2.jpg']);
    expect(toastMessages()).toContain('1 个文件超过 50 MB，已跳过');
  });

  it('只选了一个且超过 50 MB 时不打开面板', () => {
    const { result } = renderHook(() => useAttachments(vi.fn<SaveFile>()));
    act(() => result.current.choose([photo('big.jpg', MAX_FILE_BYTES + 1)]));
    expect(result.current.items).toEqual([]);
    expect(toastMessages()).toContain('文件太大（不能超过 50 MB）');
  });

  it(`一次最多保留 ${MAX_BATCH_FILES} 个`, () => {
    const { result } = renderHook(() => useAttachments(vi.fn<SaveFile>()));
    const files = Array.from({ length: MAX_BATCH_FILES + 3 }, (_, i) => photo(`${i}.jpg`));
    act(() => result.current.choose(files));
    expect(result.current.items).toHaveLength(MAX_BATCH_FILES);
    expect(result.current.items[0]?.file.name).toBe('0.jpg');
    expect(toastMessages()).toContain(
      `一次最多保存 ${MAX_BATCH_FILES} 个，已保留前 ${MAX_BATCH_FILES} 个`,
    );
  });

  it('移除一个时回收它的预览；取消时回收全部', () => {
    const { result } = renderHook(() => useAttachments(vi.fn<SaveFile>()));
    act(() => result.current.choose([photo('a.jpg'), photo('b.jpg'), photo('c.jpg')]));
    const second = result.current.items[1];
    if (!second) throw new Error('应当选中三个文件');

    act(() => result.current.remove(second.id));
    expect(result.current.items.map((item) => item.file.name)).toEqual(['a.jpg', 'c.jpg']);
    expect(revoked).toEqual(['blob:preview-2']);

    act(() => result.current.cancel());
    expect(result.current.items).toEqual([]);
    expect(revoked).toEqual(['blob:preview-2', 'blob:preview-1', 'blob:preview-3']);
  });

  it('每次重新选择都换一个 batchKey', () => {
    const { result } = renderHook(() => useAttachments(vi.fn<SaveFile>()));
    const before = result.current.batchKey;
    act(() => result.current.choose([photo('a.jpg')]));
    const first = result.current.batchKey;
    act(() => result.current.cancel());
    act(() => result.current.choose([photo('b.jpg')]));
    expect(new Set([before, first, result.current.batchKey]).size).toBe(3);
  });

  it('勾选原图后按原图保存，并记住选择', async () => {
    const saveFile = vi.fn<SaveFile>(() => Promise.resolve(true));
    const { result } = renderHook(() => useAttachments(saveFile));
    expect(result.current.original).toBe(false);

    act(() => result.current.setOriginal(true));
    expect(localStorage.getItem(ORIGINAL_PHOTOS_KEY)).toBe('1');
    act(() => result.current.choose([photo('a.jpg')]));
    await act(() => result.current.save(''));
    expect(saveFile).toHaveBeenCalledWith(expect.any(File), '', { original: true });

    const again = renderHook(() => useAttachments(saveFile));
    expect(again.result.current.original).toBe(true);
    act(() => again.result.current.setOriginal(false));
    expect(localStorage.getItem(ORIGINAL_PHOTOS_KEY)).toBeNull();
  });

  it('离开页面时回收还没回收的预览', () => {
    const { result, unmount } = renderHook(() => useAttachments(vi.fn<SaveFile>()));
    act(() => result.current.choose([photo('a.jpg'), photo('b.jpg')]));
    unmount();
    expect(revoked).toEqual(['blob:preview-1', 'blob:preview-2']);
  });
});
