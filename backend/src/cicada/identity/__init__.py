"""identity 领域：单用户登录、会话（JWT Cookie）、登录限流、设置密码。

鉴权与 CSRF 由 ``adapters/api/middleware.py`` 的 ASGI 中间件统一完成，其它领域的路由不需要
import 任何鉴权代码。设计见 ``docs/design/2026-12-07-identity-security-detailed-design.md``。
"""
