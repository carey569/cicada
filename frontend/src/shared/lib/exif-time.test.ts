import { describe, expect, it } from 'vitest';
import { jpegWithExif } from '../../test/exif-jpeg';
import { exifTimeToRfc3339, readTakenAt, takenAtFromBytes } from './exif-time';

describe('takenAtFromBytes', () => {
  it('读 DateTimeOriginal 和 OffsetTimeOriginal（小端）', () => {
    const buffer = jpegWithExif({
      ifd0: [{ tag: 0x0132, value: '2026:01:01 00:00:00' }],
      exif: [
        { tag: 0x9003, value: '2026:12:05 10:02:33' },
        { tag: 0x9011, value: '+08:00' },
      ],
    });
    expect(takenAtFromBytes(buffer)).toBe('2026-12-05T10:02:33+08:00');
  });

  it('大端字节序也能读', () => {
    const buffer = jpegWithExif({
      little: false,
      exif: [
        { tag: 0x9003, value: '2026:12:05 10:02:33' },
        { tag: 0x9011, value: '-05:00' },
      ],
    });
    expect(takenAtFromBytes(buffer)).toBe('2026-12-05T10:02:33-05:00');
  });

  it('没有拍摄时间时用 IFD0 的 DateTime，没有偏移时按手机时区', () => {
    const buffer = jpegWithExif({ ifd0: [{ tag: 0x0132, value: '2026:12:01 08:00:00' }] });
    expect(takenAtFromBytes(buffer)).toBe(new Date(2026, 11, 1, 8, 0, 0).toISOString());
  });

  it('不是 JPEG、没有 Exif 时返回 undefined', () => {
    expect(takenAtFromBytes(new Uint8Array([0x89, 0x50, 0x4e, 0x47]).buffer)).toBeUndefined();
    expect(takenAtFromBytes(new Uint8Array([0xff, 0xd8, 0xff, 0xda, 0, 2]).buffer)).toBeUndefined();
    expect(takenAtFromBytes(jpegWithExif())).toBeUndefined();
  });
});

describe('exifTimeToRfc3339', () => {
  it.each(['', '0000:00:00 00:00:00', '2026:13:01 10:00:00', '2026-12-01 10:00:00'])(
    '不合法的时间 %s 返回 undefined',
    (raw) => {
      expect(exifTimeToRfc3339(raw)).toBeUndefined();
    },
  );
});

describe('readTakenAt', () => {
  it('只读 JPEG，读不出时不抛异常', async () => {
    const buffer = jpegWithExif({ exif: [{ tag: 0x9003, value: '2026:12:05 10:02:33' }] });
    const photo = new File([buffer], 'a.jpg', { type: 'image/jpeg' });
    expect(await readTakenAt(photo)).toBe(new Date(2026, 11, 5, 10, 2, 33).toISOString());
    expect(await readTakenAt(new File([buffer], 'a.png', { type: 'image/png' }))).toBeUndefined();
    expect(
      await readTakenAt(new File(['broken'], 'b.jpg', { type: 'image/jpeg' })),
    ).toBeUndefined();
  });
});
