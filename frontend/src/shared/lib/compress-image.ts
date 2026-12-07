/*
 * 上传前压缩照片：长边超过 maxEdge 时等比缩小并转成 JPEG。
 * 解码失败（如部分浏览器不支持 HEIC）或无需压缩时返回原文件，由后端处理。
 */

const SMALL_FILE_BYTES = 2 * 1024 * 1024;

export interface Size {
  width: number;
  height: number;
}

/** 等比缩放后的尺寸；长边不超过 maxEdge 时原样返回。 */
export function fitWithin(size: Size, maxEdge: number): Size {
  const longEdge = Math.max(size.width, size.height);
  if (longEdge <= maxEdge) return size;
  const scale = maxEdge / longEdge;
  return {
    width: Math.max(1, Math.round(size.width * scale)),
    height: Math.max(1, Math.round(size.height * scale)),
  };
}

/** 解码与重新编码的实现，测试时可以替换成替身。 */
export interface ImageCodec {
  decode(file: Blob): Promise<{ size: Size; source: CanvasImageSource; close(): void }>;
  encode(source: CanvasImageSource, target: Size, quality: number): Promise<Blob>;
}

export const browserImageCodec: ImageCodec = {
  async decode(file) {
    // imageOrientation: 'from-image' 保留相机写在 EXIF 里的旋转方向
    const bitmap = await createImageBitmap(file, { imageOrientation: 'from-image' });
    return {
      size: { width: bitmap.width, height: bitmap.height },
      source: bitmap,
      close: () => bitmap.close(),
    };
  },
  async encode(source, target, quality) {
    if (typeof OffscreenCanvas === 'function') {
      const canvas = new OffscreenCanvas(target.width, target.height);
      const context = canvas.getContext('2d');
      if (!context) throw new Error('无法创建画布');
      context.drawImage(source, 0, 0, target.width, target.height);
      return canvas.convertToBlob({ type: 'image/jpeg', quality });
    }
    const canvas = document.createElement('canvas');
    canvas.width = target.width;
    canvas.height = target.height;
    const context = canvas.getContext('2d');
    if (!context) throw new Error('无法创建画布');
    context.drawImage(source, 0, 0, target.width, target.height);
    return new Promise<Blob>((resolve, reject) => {
      canvas.toBlob(
        (blob) => (blob ? resolve(blob) : reject(new Error('图片编码失败'))),
        'image/jpeg',
        quality,
      );
    });
  },
};

/** 长边超过 maxEdge 时等比缩小并转成 JPEG；解码失败或无需压缩时返回原文件。 */
export async function compressImage(
  file: Blob,
  maxEdge = 2048,
  quality = 0.85,
  codec: ImageCodec = browserImageCodec,
): Promise<Blob> {
  if (file.type === 'image/gif') return file; // 保留动图
  let decoded: Awaited<ReturnType<ImageCodec['decode']>>;
  try {
    decoded = await codec.decode(file);
  } catch {
    return file;
  }
  try {
    const target = fitWithin(decoded.size, maxEdge);
    const needsResize = target.width !== decoded.size.width;
    if (!needsResize && file.size < SMALL_FILE_BYTES) return file;
    const compressed = await codec.encode(decoded.source, target, quality);
    return compressed.size < file.size ? compressed : file;
  } catch {
    return file;
  } finally {
    decoded.close();
  }
}
