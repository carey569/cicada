export interface Session {
  authenticated: boolean;
  /** 会话过期时间；用设备令牌登录（iPhone App）时没有 */
  expiresAt: Date | undefined;
  /** 用户时区（user.timezone）；后端没给时为 undefined，使用设备时区 */
  timeZone: string | undefined;
}
