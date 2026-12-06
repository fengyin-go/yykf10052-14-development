"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import hsm, resource

# hsm 含 /api/hsm/... 固定路径，必须排在动态模块资源路由之前。
ROUTERS = [hsm, resource]
