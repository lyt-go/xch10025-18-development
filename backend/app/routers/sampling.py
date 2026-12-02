"""采样包交接工作流接口。

主路径前缀 /api/sampling-packages（REST 复数），同时提供：
- /api/sampling-package/...        （单数连字符别名）
- /api/sampling_package/...        （与通用模块 key 一致的下划线别名）

通用资源路由 /api/sampling_package（列表/详情/动作）由 resource.py 分派到
SamplingPackageService，本路由只承载需要结构化请求体或文件下载的工作流动作。
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from app.services import sampling_package as engine

router = APIRouter(tags=["采样包交接"])


async def _json_body(request: Request) -> dict[str, Any]:
    try:
        data = await request.json()
    except Exception:
        return {}
    return data if isinstance(data, dict) else {"_payload": data}


def _ok(result: dict[str, Any]) -> dict[str, Any]:
    """业务规则失败也以 200 + {ok:false} 回执，与现有动作接口约定一致。"""
    return result


# ── 列表 / 详情 ────────────────────────────────────────────────────────────

async def list_packages() -> dict[str, Any]:
    packages = engine.list_packages()
    return {"items": [engine.package_summary(pkg) for pkg in packages], "total": len(packages)}


async def get_package(ref: str) -> dict[str, Any]:
    pkg = engine.get_package(ref)
    if pkg is None:
        raise HTTPException(status_code=404, detail=f"采样包 {ref} 不存在")
    return {"ok": True, "message": "采样包详情", "package": pkg}


async def list_confirmations(ref: str) -> dict[str, Any]:
    pkg = engine.get_package(ref)
    if pkg is None:
        raise HTTPException(status_code=404, detail=f"采样包 {ref} 不存在")
    return {"ok": True, "package_no": pkg.get("包号"), "confirmations": pkg.get("confirmations", [])}


# ── 导出 ───────────────────────────────────────────────────────────────────

async def export_package(ref: str, format: str = Query(default="json", alias="format")) -> Response:
    result = engine.export_package(ref, format)
    if not result.get("ok"):
        raise HTTPException(status_code=404 if "不存在" in result.get("message", "") else 400,
                            detail=result.get("message"))
    return Response(
        content=result["body"],
        media_type=result["media_type"],
        headers={"Content-Disposition": f'attachment; filename="{result["filename"]}"'},
    )


# ── 工作流动作 ─────────────────────────────────────────────────────────────

async def import_observations(ref: str, request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception:
        body = {}
    return _ok(engine.import_observations(ref, body if isinstance(body, (dict, list)) else {}))


async def import_package_file(request: Request) -> dict[str, Any]:
    """集合级导入：可直接回导导出的采样包文档（按文档内包号定位），或带 ref/package_id。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    ref: Any = "1"
    if isinstance(body, dict):
        nested = body.get("package") if isinstance(body.get("package"), dict) else None
        container = nested or body
        if isinstance(container, dict):
            ref = (container.get("id") or container.get("包号") or container.get("package_no")
                   or body.get("ref") or body.get("package_id") or "1")
    return _ok(engine.import_observations(str(ref), body if isinstance(body, (dict, list)) else {}))


async def handback(ref: str, request: Request) -> dict[str, Any]:
    return _ok(engine.handback(ref, await _json_body(request)))


async def apply_boundary_correction(ref: str, request: Request) -> dict[str, Any]:
    return _ok(engine.apply_boundary_correction(ref, await _json_body(request)))


async def confirm_boundary(ref: str, request: Request) -> dict[str, Any]:
    return _ok(engine.confirm_boundary(ref, await _json_body(request)))


async def submit_resample(ref: str, request: Request) -> dict[str, Any]:
    return _ok(engine.submit_resample(ref, await _json_body(request)))


async def adopt_segmented(ref: str, request: Request) -> dict[str, Any]:
    return _ok(engine.adopt_segmented(ref, await _json_body(request)))


async def adopt_whole(ref: str, request: Request) -> dict[str, Any]:
    return _ok(engine.adopt_whole(ref, await _json_body(request)))


async def reset_packages() -> dict[str, Any]:
    return engine.reset_packages()


# ── 路由别名注册（同一处理器挂到多套路径，兼容不同调用约定） ────────────────

def _register_get(paths: list[str], handler: Any) -> None:
    for path in paths:
        router.add_api_route(path, handler, methods=["GET"])


def _register_post(paths: list[str], handler: Any) -> None:
    for path in paths:
        router.add_api_route(path, handler, methods=["POST"])


_REGEX_REF = "{ref}"

_register_get(
    ["/api/sampling-packages", "/api/sampling-package"],
    list_packages,
)
_register_get(
    [f"/api/sampling-packages/{_REGEX_REF}", f"/api/sampling-package/{_REGEX_REF}"],
    get_package,
)
_register_get(
    [f"/api/sampling_package/{_REGEX_REF}/detail"],
    get_package,
)
_register_get(
    [f"/api/sampling-packages/{_REGEX_REF}/confirmations",
     f"/api/sampling-package/{_REGEX_REF}/confirmations",
     f"/api/sampling_package/{_REGEX_REF}/confirmations"],
    list_confirmations,
)
_register_get(
    [f"/api/sampling-packages/{_REGEX_REF}/export",
     f"/api/sampling-package/{_REGEX_REF}/export",
     f"/api/sampling_package/{_REGEX_REF}/export"],
    export_package,
)

_register_post(
    ["/api/sampling-packages/reset", "/api/sampling-package/reset", "/api/sampling_package/reset"],
    reset_packages,
)
_register_post(
    ["/api/sampling-packages/import", "/api/sampling-package/import", "/api/sampling_package/import"],
    import_package_file,
)
_register_post(
    [f"/api/sampling-packages/{_REGEX_REF}/import",
     f"/api/sampling-packages/{_REGEX_REF}/backfill",
     f"/api/sampling-packages/{_REGEX_REF}/observations/import",
     f"/api/sampling-package/{_REGEX_REF}/import",
     f"/api/sampling-package/{_REGEX_REF}/backfill",
     f"/api/sampling_package/{_REGEX_REF}/import",
     f"/api/sampling_package/{_REGEX_REF}/backfill"],
    import_observations,
)
_register_post(
    [f"/api/sampling-packages/{_REGEX_REF}/handback",
     f"/api/sampling-package/{_REGEX_REF}/handback",
     f"/api/sampling_package/{_REGEX_REF}/handback"],
    handback,
)
_register_post(
    [f"/api/sampling-packages/{_REGEX_REF}/boundary-corrections",
     f"/api/sampling-packages/{_REGEX_REF}/boundary",
     f"/api/sampling-package/{_REGEX_REF}/boundary-corrections",
     f"/api/sampling_package/{_REGEX_REF}/boundary-corrections"],
    apply_boundary_correction,
)
_register_post(
    [f"/api/sampling-packages/{_REGEX_REF}/confirm-boundary",
     f"/api/sampling-packages/{_REGEX_REF}/review-boundary",
     f"/api/sampling-package/{_REGEX_REF}/confirm-boundary",
     f"/api/sampling_package/{_REGEX_REF}/confirm-boundary"],
    confirm_boundary,
)
_register_post(
    [f"/api/sampling-packages/{_REGEX_REF}/resample",
     f"/api/sampling-packages/{_REGEX_REF}/resample-result",
     f"/api/sampling-packages/{_REGEX_REF}/submit-resample",
     f"/api/sampling-package/{_REGEX_REF}/resample",
     f"/api/sampling_package/{_REGEX_REF}/resample"],
    submit_resample,
)
_register_post(
    [f"/api/sampling-packages/{_REGEX_REF}/adopt-segmented",
     f"/api/sampling-packages/{_REGEX_REF}/adopt/segmented",
     f"/api/sampling-packages/{_REGEX_REF}/segmented",
     f"/api/sampling-package/{_REGEX_REF}/adopt-segmented",
     f"/api/sampling_package/{_REGEX_REF}/adopt-segmented"],
    adopt_segmented,
)
_register_post(
    [f"/api/sampling-packages/{_REGEX_REF}/adopt-whole",
     f"/api/sampling-packages/{_REGEX_REF}/adopt/whole",
     f"/api/sampling-packages/{_REGEX_REF}/whole",
     f"/api/sampling-package/{_REGEX_REF}/adopt-whole",
     f"/api/sampling_package/{_REGEX_REF}/adopt-whole"],
    adopt_whole,
)

# 便于调试：未捕获的 JSON 序列化兜底（default=str 已在 FastAPI 内处理常见类型）。
__all__ = ["router"]
