/** 测试用：拼一个带 EXIF 的最小 JPEG（读拍摄时间的测试用）。 */

export interface AsciiTag {
  tag: number;
  value: string;
}

/** 拼一个最小的 JPEG：SOI + APP1(Exif) + SOS。IFD0 里可放 DateTime，Exif IFD 里放拍摄时间和偏移。 */
export function jpegWithExif(
  options: { ifd0?: AsciiTag[]; exif?: AsciiTag[]; little?: boolean } = {},
): ArrayBuffer {
  const little = options.little ?? true;
  const ifd0Tags = options.ifd0 ?? [];
  const exifTags = options.exif ?? [];
  const bytes: number[] = [];
  const u16 = (n: number): number[] => (little ? [n & 0xff, n >> 8] : [n >> 8, n & 0xff]);
  const u32 = (n: number): number[] => {
    const b = [n & 0xff, (n >> 8) & 0xff, (n >> 16) & 0xff, (n >>> 24) & 0xff];
    return little ? b : b.reverse();
  };
  const ascii = (s: string): number[] => [...Array.from(s, (c) => c.charCodeAt(0)), 0];

  // TIFF 布局：头 8 字节 → IFD0 → Exif IFD → 字符串数据
  const ifd0Count = ifd0Tags.length + (exifTags.length > 0 ? 1 : 0);
  const ifd0Size = 2 + ifd0Count * 12 + 4;
  const exifOffset = 8 + ifd0Size;
  const exifSize = exifTags.length > 0 ? 2 + exifTags.length * 12 + 4 : 0;
  let dataOffset = exifOffset + exifSize;
  const data: number[] = [];
  const entry = (tag: AsciiTag): number[] => {
    const value = ascii(tag.value);
    const head = [...u16(tag.tag), ...u16(2), ...u32(value.length)];
    if (value.length <= 4) return [...head, ...value, ...Array<number>(4 - value.length).fill(0)];
    const at = dataOffset;
    dataOffset += value.length;
    data.push(...value);
    return [...head, ...u32(at)];
  };
  const tiff: number[] = [...(little ? [0x49, 0x49] : [0x4d, 0x4d]), ...u16(42), ...u32(8)];
  tiff.push(...u16(ifd0Count));
  for (const tag of ifd0Tags) tiff.push(...entry(tag));
  if (exifTags.length > 0) tiff.push(...u16(0x8769), ...u16(4), ...u32(1), ...u32(exifOffset));
  tiff.push(...u32(0));
  if (exifTags.length > 0) {
    tiff.push(...u16(exifTags.length));
    for (const tag of exifTags) tiff.push(...entry(tag));
    tiff.push(...u32(0));
  }
  tiff.push(...data);

  const app1 = [...Array.from('Exif', (c) => c.charCodeAt(0)), 0, 0, ...tiff];
  const size = app1.length + 2;
  bytes.push(0xff, 0xd8, 0xff, 0xe1, size >> 8, size & 0xff, ...app1, 0xff, 0xda, 0, 2);
  return new Uint8Array(bytes).buffer;
}
