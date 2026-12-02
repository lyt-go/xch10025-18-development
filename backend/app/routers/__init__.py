"""业务路由汇总：采样包工作流路由优先注册，其余模块共用一套资源路由。"""
from __future__ import annotations

from app.routers import sampling, resource, cross_module

# sampling 在前：其 /api/sampling-packages 等多段路径先于 /api/{module} 动态路由匹配。
ROUTERS = [sampling, resource, cross_module]
