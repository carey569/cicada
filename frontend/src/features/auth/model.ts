export interface Session {
  authenticated: boolean;
  expiresAt: Date;
  /** 用户时区（user.timezone）；后端没给时为 undefined，使用设备时区 */
  timeZone: string | undefined;
}
