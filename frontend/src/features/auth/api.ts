import { request } from '../../shared/api/client';
import type { components } from '../../shared/api/schema';
import type { Session } from './model';

type MeDto = components['schemas']['MeOut'];
type LoginRequest = components['schemas']['LoginIn'];
type LoginResultDto = components['schemas']['LoginOut'];
type LogoutRequest = components['schemas']['LogoutIn'];

/** GET /api/v1/auth/me：判断登录状态（令牌在 HttpOnly Cookie 里，前端读不到）。 */
export async function fetchMe(signal?: AbortSignal): Promise<Session> {
  const dto = await request<MeDto>('/api/v1/auth/me', { signal });
  return {
    authenticated: dto.authenticated ?? true,
    expiresAt: dto.expiresAt === null ? undefined : new Date(dto.expiresAt),
    timeZone: dto.timezone,
  };
}

/** POST /api/v1/auth/login：成功后服务端下发 Cookie。 */
export async function login(password: string): Promise<void> {
  const body: LoginRequest = { password };
  await request<LoginResultDto>('/api/v1/auth/login', { method: 'POST', body });
}

/** POST /api/v1/auth/logout：清除本设备的 Cookie。 */
export async function logout(allDevices = false): Promise<void> {
  const body: LogoutRequest = { allDevices };
  await request<null>('/api/v1/auth/logout', { method: 'POST', body });
}
