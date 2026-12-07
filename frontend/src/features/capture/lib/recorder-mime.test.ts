import { describe, expect, it } from 'vitest';
import { extensionForMime, pickRecorderFormat } from './recorder-mime';

describe('pickRecorderFormat', () => {
  it('按 webm → mp4 → ogg 的顺序选第一个支持的格式', () => {
    expect(pickRecorderFormat(() => true)).toEqual({
      mimeType: 'audio/webm;codecs=opus',
      extension: 'webm',
    });
    expect(pickRecorderFormat((type) => type === 'audio/mp4')).toEqual({
      mimeType: 'audio/mp4',
      extension: 'm4a',
    });
    expect(pickRecorderFormat((type) => type.startsWith('audio/ogg'))).toEqual({
      mimeType: 'audio/ogg;codecs=opus',
      extension: 'ogg',
    });
  });

  it('都不支持时不传 mimeType，用浏览器默认', () => {
    expect(pickRecorderFormat(() => false)).toEqual({ mimeType: undefined, extension: 'webm' });
  });

  it('以实际产出的类型取扩展名', () => {
    expect(extensionForMime('audio/mp4;codecs=mp4a.40.2')).toBe('m4a');
    expect(extensionForMime('audio/webm;codecs=opus')).toBe('webm');
    expect(extensionForMime('audio/ogg')).toBe('ogg');
  });
});
