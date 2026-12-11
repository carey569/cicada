/*
 * 从 JPEG 的 EXIF 里读拍摄时间（照片相册设计 §2）。上传前压缩照片会丢掉 EXIF，所以先读出来单独上传。
 * 只读开头 128 KB 里的 APP1 段，取 DateTimeOriginal（没有时取 DateTime）和 OffsetTimeOriginal；
 * 不读 GPS。读不出时返回 undefined，不抛异常。
 */

const HEAD_BYTES = 128 * 1024;
const TAG_DATETIME = 0x0132;
const TAG_EXIF_IFD = 0x8769;
const TAG_DATETIME_ORIGINAL = 0x9003;
const TAG_OFFSET_TIME_ORIGINAL = 0x9011;
const TYPE_ASCII = 2;
const TYPE_LONG = 4;

const EXIF_TIME = /^(\d{4}):(\d{2}):(\d{2})[ T](\d{2}):(\d{2}):(\d{2})/;
const OFFSET = /^([+-])(\d{2}):(\d{2})$/;

interface Tiff {
  view: DataView;
  start: number;
  little: boolean;
}

/** 一个 IFD 里的项：标签 → 值（字符串或数字） */
type IfdEntries = Map<number, string | number>;

function readAscii(view: DataView, offset: number, length: number): string {
  let text = '';
  for (let i = 0; i < length && offset + i < view.byteLength; i += 1) {
    const code = view.getUint8(offset + i);
    if (code === 0) break;
    text += String.fromCharCode(code);
  }
  return text;
}

function readIfd(tiff: Tiff, ifdOffset: number): IfdEntries {
  const { view, start, little } = tiff;
  const entries: IfdEntries = new Map();
  const base = start + ifdOffset;
  if (base + 2 > view.byteLength) return entries;
  const count = view.getUint16(base, little);
  for (let i = 0; i < count; i += 1) {
    const entry = base + 2 + i * 12;
    if (entry + 12 > view.byteLength) break;
    const tag = view.getUint16(entry, little);
    const type = view.getUint16(entry + 2, little);
    const length = view.getUint32(entry + 4, little);
    if (type === TYPE_ASCII) {
      // 4 字节以内的值直接放在项里，否则是相对 TIFF 头的偏移
      const at = length <= 4 ? entry + 8 : start + view.getUint32(entry + 8, little);
      entries.set(tag, readAscii(view, at, length));
    } else if (type === TYPE_LONG) {
      entries.set(tag, view.getUint32(entry + 8, little));
    }
  }
  return entries;
}

/** 在 JPEG 里找到 Exif 段，返回 TIFF 头的位置；不是 JPEG 或没有 Exif 时返回 undefined。 */
function findTiff(view: DataView): Tiff | undefined {
  if (view.byteLength < 4 || view.getUint16(0) !== 0xffd8) return undefined;
  let offset = 2;
  while (offset + 4 <= view.byteLength) {
    const marker = view.getUint16(offset);
    if ((marker & 0xff00) !== 0xff00 || marker === 0xffda) return undefined; // 到了图像数据
    const size = view.getUint16(offset + 2);
    if (marker === 0xffe1 && readAscii(view, offset + 4, 4) === 'Exif') {
      const start = offset + 10;
      if (start + 8 > view.byteLength) return undefined;
      const order = view.getUint16(start);
      if (order !== 0x4949 && order !== 0x4d4d) return undefined;
      const little = order === 0x4949;
      if (view.getUint16(start + 2, little) !== 42) return undefined;
      return { view, start, little };
    }
    offset += 2 + size;
  }
  return undefined;
}

/**
 * EXIF 的「YYYY:MM:DD HH:MM:SS」→ RFC 3339。有偏移（+08:00）时照写；没有时按手机当前时区解释。
 * 不合法的时间（如全 0 的占位）返回 undefined。
 */
export function exifTimeToRfc3339(raw: string, offset?: string): string | undefined {
  const match = EXIF_TIME.exec(raw.trim());
  if (!match) return undefined;
  const [year, month, day, hour, minute, second] = match.slice(1).map(Number);
  if (
    year === undefined ||
    month === undefined ||
    day === undefined ||
    hour === undefined ||
    minute === undefined ||
    second === undefined
  ) {
    return undefined;
  }
  const local = new Date(year, month - 1, day, hour, minute, second);
  const valid =
    year > 0 &&
    local.getFullYear() === year &&
    local.getMonth() === month - 1 &&
    local.getDate() === day &&
    local.getHours() === hour;
  if (!valid) return undefined;
  const zone = offset === undefined ? null : OFFSET.exec(offset.trim());
  if (zone) {
    const pad = (n: number): string => String(n).padStart(2, '0');
    return `${String(year).padStart(4, '0')}-${pad(month)}-${pad(day)}T${pad(hour)}:${pad(minute)}:${pad(second)}${zone[0]}`;
  }
  return local.toISOString();
}

/** 从 JPEG 的字节里读拍摄时间。 */
export function takenAtFromBytes(bytes: ArrayBuffer): string | undefined {
  const view = new DataView(bytes);
  const tiff = findTiff(view);
  if (!tiff) return undefined;
  const ifd0 = readIfd(tiff, view.getUint32(tiff.start + 4, tiff.little));
  const pointer = ifd0.get(TAG_EXIF_IFD);
  const exif: IfdEntries = typeof pointer === 'number' ? readIfd(tiff, pointer) : new Map();
  const original = exif.get(TAG_DATETIME_ORIGINAL);
  const offset = exif.get(TAG_OFFSET_TIME_ORIGINAL);
  const plain = ifd0.get(TAG_DATETIME);
  const raw = typeof original === 'string' && original !== '' ? original : plain;
  if (typeof raw !== 'string') return undefined;
  return exifTimeToRfc3339(raw, typeof offset === 'string' ? offset : undefined);
}

async function headBytes(file: Blob): Promise<ArrayBuffer> {
  const head = file.slice(0, HEAD_BYTES);
  if (typeof head.arrayBuffer === 'function') return head.arrayBuffer();
  return new Response(head).arrayBuffer();
}

/** 读照片的拍摄时间（只认 JPEG）；读不出时返回 undefined。 */
export async function readTakenAt(file: Blob): Promise<string | undefined> {
  if (file.type !== '' && file.type !== 'image/jpeg') return undefined;
  try {
    return takenAtFromBytes(await headBytes(file));
  } catch {
    return undefined;
  }
}
