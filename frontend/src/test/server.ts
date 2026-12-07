import { setupServer } from 'msw/node';

/** 测试用的接口模拟（MSW）；各测试用 server.use(...) 加自己的处理函数。 */
export const server = setupServer();
