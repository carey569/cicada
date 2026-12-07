/*
 * 录音格式协商（前端设计 §5.1）：按顺序选第一个支持的格式。
 * 后端统一用 ffmpeg 转码，前端不转码；上传时文件名按实际类型取扩展名。
 */

export interface RecorderFormat {
  /** undefined 表示不传 mimeType，用浏览器默认 */
  mimeType: string | undefined;
  extension: string;
}

const CANDIDATES: ReadonlyArray<RecorderFormat & { mimeType: string }> = [
  { mimeType: 'audio/webm;codecs=opus', extension: 'webm' }, // Chrome、Edge、Android
  { mimeType: 'audio/mp4', extension: 'm4a' }, // iOS Safari、macOS Safari
  { mimeType: 'audio/ogg;codecs=opus', extension: 'ogg' }, // Firefox
];

export function pickRecorderFormat(isTypeSupported: (mimeType: string) => boolean): RecorderFormat {
  for (const candidate of CANDIDATES) {
    if (isTypeSupported(candidate.mimeType)) return candidate;
  }
  return { mimeType: undefined, extension: 'webm' };
}

/** 以 recorder.mimeType（实际产出的类型）为准取扩展名。 */
export function extensionForMime(mimeType: string): string {
  const base = mimeType.split(';')[0]?.trim().toLowerCase() ?? '';
  if (base === 'audio/mp4' || base === 'audio/aac' || base === 'audio/x-m4a') return 'm4a';
  if (base === 'audio/ogg') return 'ogg';
  if (base === 'audio/wav' || base === 'audio/wave') return 'wav';
  if (base === 'audio/mpeg') return 'mp3';
  return 'webm';
}
