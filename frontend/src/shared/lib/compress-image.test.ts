import { describe, expect, it, vi } from 'vitest';
import { compressImage, fitWithin, type ImageCodec } from './compress-image';

function fakeCodec(size: { width: number; height: number }, outputBytes: number) {
  const encode = vi.fn<ImageCodec['encode']>(() =>
    Promise.resolve(new Blob([new Uint8Array(outputBytes)], { type: 'image/jpeg' })),
  );
  const close = vi.fn();
  const codec: ImageCodec = {
    decode: () => Promise.resolve({ size, source: document.createElement('canvas'), close }),
    encode,
  };
  return { codec, encode, close };
}

function file(bytes: number, type = 'image/jpeg'): File {
  return new File([new Uint8Array(bytes)], 'photo.jpg', { type });
}

describe('fitWithin', () => {
  it('长边超过上限时等比缩小，否则不变', () => {
    expect(fitWithin({ width: 4032, height: 3024 }, 2048)).toEqual({ width: 2048, height: 1536 });
    expect(fitWithin({ width: 3000, height: 6000 }, 2048)).toEqual({ width: 1024, height: 2048 });
    expect(fitWithin({ width: 800, height: 600 }, 2048)).toEqual({ width: 800, height: 600 });
  });
});

describe('compressImage', () => {
  it('大图缩小到长边 2048 并转成 JPEG', async () => {
    const { codec, encode, close } = fakeCodec({ width: 4032, height: 3024 }, 1000);
    const result = await compressImage(file(5_000_000), 2048, 0.85, codec);
    expect(encode).toHaveBeenCalledWith(expect.anything(), { width: 2048, height: 1536 }, 0.85);
    expect(result.size).toBe(1000);
    expect(close).toHaveBeenCalled();
  });

  it('小图（长边不超过 2048 且小于 2 MB）不处理', async () => {
    const { codec, encode } = fakeCodec({ width: 1200, height: 900 }, 10);
    const original = file(500_000);
    expect(await compressImage(original, 2048, 0.85, codec)).toBe(original);
    expect(encode).not.toHaveBeenCalled();
  });

  it('压缩后比原文件还大时用原文件', async () => {
    const { codec } = fakeCodec({ width: 4000, height: 3000 }, 9_000_000);
    const original = file(3_000_000);
    expect(await compressImage(original, 2048, 0.85, codec)).toBe(original);
  });

  it('GIF 不处理；解码失败（如 HEIC）原样返回', async () => {
    const gif = file(5_000_000, 'image/gif');
    const { codec } = fakeCodec({ width: 4000, height: 3000 }, 10);
    expect(await compressImage(gif, 2048, 0.85, codec)).toBe(gif);
    const heic = file(5_000_000, 'image/heic');
    const failing: ImageCodec = { ...codec, decode: () => Promise.reject(new Error('不支持')) };
    expect(await compressImage(heic, 2048, 0.85, failing)).toBe(heic);
  });
});
