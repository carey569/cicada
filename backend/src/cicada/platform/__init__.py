"""横切基础设施：配置、日志、统一响应、数据库、任务队列、worker 唤醒、事件、文件。

这里不出现任何业务概念。只能被各领域的 adapters 和组合根 import，不能被 domain、app import。
"""
