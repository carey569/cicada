/*
 * 用户时区。登录后由 GET /api/v1/auth/me 返回的 timezone 设置（app 层负责调用 setUserTimeZone）；
 * 没有拿到时使用设备时区。时间的存储和传输都是 UTC，只在显示和输入时换算。
 */

let userTimeZone: string | undefined;

/** 设备当前时区（IANA 名称）。 */
export function deviceTimeZone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone;
}

/** 判断时区名是否有效。 */
export function isValidTimeZone(timeZone: string): boolean {
  try {
    const formatter = new Intl.DateTimeFormat('en-US', { timeZone });
    return formatter.resolvedOptions().timeZone !== '';
  } catch {
    return false;
  }
}

/** 当前用户时区：服务端设置优先，否则用设备时区。 */
export function getUserTimeZone(): string {
  return userTimeZone ?? deviceTimeZone();
}

/** 设置用户时区；无效值会被忽略。 */
export function setUserTimeZone(timeZone: string | null | undefined): void {
  userTimeZone =
    timeZone !== null && timeZone !== undefined && isValidTimeZone(timeZone) ? timeZone : undefined;
}
