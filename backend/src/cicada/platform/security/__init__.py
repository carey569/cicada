"""与业务无关的安全工具，给各领域的适配器用（主要是 records）。

- ``ssrf``：地址检查（``is_public_address``）、URL 检查（``SsrfPolicy``）、
  固定解析结果并逐跳复核的 httpx 传输层（``GuardedTransport``）。
- ``fetch``：安全抓取（``SafeFetcher``）：手动跟随重定向（每跳重新检查）、超时、解压后大小上限。
- ``uploads``：上传文件按文件头识别真实类型（``UploadGuard``、``detect_upload_type``）、
  大小上限、DOCX 解压炸弹和图片像素上限检查、原始文件名清洗。
- ``downloads``：文件下载的安全响应头（``download_headers``、``file_download_response``）。

规则来源：``docs/design/2026-12-07-identity-security-detailed-design.md`` 第 7、8 节。
"""
