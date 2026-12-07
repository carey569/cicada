/** 触发浏览器保存文件（数据导出）。 */
export function saveBlob(blob: Blob, fileName: string): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = fileName;
  anchor.rel = 'noopener';
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  // 给浏览器留出开始下载的时间再回收
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}
