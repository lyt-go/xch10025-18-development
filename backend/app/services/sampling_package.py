"""采样包交接领域服务：栖息地调查导出采样包 → 现场回填凭据 → 回交种群普查
→ 普查负责人分段采用 / 等待边界复核后整条采用 → 复核员确认南段新边界并发出补采
→ 外业从原包提交新补采 → 复核齐备后整条采用。

业务不变量（与交接场景一一对应）：

1. 周三(2026-06-03)甲按旧有效路线采完样带 A，A-P1=4、A-P2=6（北段，边界内）、
   A-P3=3（南段，周四边界更正后越界），三处现场签收凭据真实、已确认且未撤销，
   原始观察与现场依据在回交后继续保留、可在详情页回查。
2. 周四(2026-06-04)边界更正 + 南段复查限制只针对当前路线南段；未完成南段复核
   与补采前，分段采用只能确认边界内两处（合计 10 只、两个位置），整条采用也被
   拒绝；任何路径都不得把三处合并成本期 13 只。
3. 周四之后补填成周三、但没有有效现场签收凭据的记录，不能计为旧时段采到。
4. 南段补采必须是周四更正之后的新实地观察、新观察点/新凭据；不得把周三 A-P3
   的观察或签收凭据冒充补采结果。
5. 同一采样包 + 同一实地观察重复导入按指纹幂等，不重复落记录、不重复产生普查确认。
6. 样带 B 尚未有人走过，禁止把 A 的记录（或其凭据/点位）回填到 B。
7. 已采用样带详情可回查现场实际时间（observed_at）与包号（包号/package_no）。
"""
from __future__ import annotations

import copy
import csv
import hashlib
import io
import json
from datetime import datetime
from typing import Any, Callable

from app.seed import SEED_ROWS
from app.services.base import BaseModuleService
from app.store import store

MODULE = "sampling_package"
WEDNESDAY = "2026-06-03"
THURSDAY = "2026-06-04"
PACKAGE_FORMAT = "wildlife-sampling-package/v1"


class RuleError(Exception):
    """业务规则拒绝（路由层按 ok=false 回执，不做 500）。"""


# ──────────────────────────────────────────────────────────────────────────
# 通用小工具
# ──────────────────────────────────────────────────────────────────────────

def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def pick(payload: dict[str, Any], *keys: str, default: Any = None) -> Any:
    """按候选键名依次取第一个非空值（兼容中英文字段名）。"""
    if not isinstance(payload, dict):
        return default
    for key in keys:
        value = payload.get(key)
        if value is not None and str(value).strip() != "":
            return value
    return default


def as_int(value: Any, default: int | None = None) -> int | None:
    if value is None or value == "":
        return default
    try:
        return int(float(str(value).replace("只", "").strip()))
    except (TypeError, ValueError):
        return default


def date_part(value: Any) -> str:
    text = str(value or "").strip().replace("T", " ")
    return text[:10] if len(text) >= 10 else text


def truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("true", "1", "yes", "y", "是", "已撤销", "撤销", "作废", "无效")


def observation_fingerprint(obs: dict[str, Any]) -> str:
    cred = obs.get("credential") if isinstance(obs.get("credential"), dict) else {}
    cred_no = str(cred.get("credential_no") or cred.get("签收编号") or "").strip()
    if cred_no:
        return f"cred:{cred_no}"
    basis = "|".join(
        str(obs.get(k, ""))
        for k in ("transect_code", "point_code", "observed_at", "count", "observer", "location")
    )
    return "obs:" + hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16]


def credential_of(raw: dict[str, Any]) -> dict[str, Any]:
    """从嵌套 credential/signoff 或扁平字段中提取现场签收凭据。"""
    nested = raw.get("credential") if isinstance(raw.get("credential"), dict) else None
    if nested is None and isinstance(raw.get("signoff"), dict):
        nested = raw["signoff"]
    if nested is None and isinstance(raw.get("凭据"), dict):
        nested = raw["凭据"]
    src = nested or {}

    def grab(*keys: str) -> Any:
        for key in keys:
            value = src.get(key)
            if value not in (None, ""):
                return value
        for key in keys:
            value = raw.get(key)
            if value not in (None, ""):
                return value
        return None

    status = str(grab("status", "credential_status", "signoff_status", "凭据状态", "签收状态") or "已确认")
    revoked = truthy(grab("revoked", "is_revoked", "撤销", "已撤销")) or ("撤销" in status) or ("作废" in status)
    return {
        "credential_no": str(grab("credential_no", "credential_id", "signoff_no", "签收编号", "凭据编号", "签收单号", "凭证号") or "").strip(),
        "signer": str(grab("signer", "signed_by", "签收人", "签收人姓名", "签收者") or "").strip(),
        "signed_at": str(grab("signed_at", "signed_time", "签收时间", "凭据时间", "签收时刻") or "").strip(),
        "status": status,
        "confirmed": ("确认" in status and not revoked),
        "revoked": revoked,
        "record": str(grab("record", "credential_record", "签收记录", "凭据说明") or "").strip(),
    }


def credential_valid(cred: dict[str, Any] | None) -> bool:
    if not cred:
        return False
    if cred.get("revoked"):
        return False
    if not (cred.get("credential_no") and cred.get("signer") and cred.get("signed_at")):
        return False
    status = str(cred.get("status") or "")
    if any(bad in status for bad in ("撤销", "作废", "无效", "拒绝")):
        return False
    return True


def _match_package(row: dict[str, Any], ref: Any) -> bool:
    if ref is None:
        return False
    if isinstance(ref, int) or (isinstance(ref, str) and ref.isdigit()):
        return int(row.get("id", -1)) == int(ref)
    key = str(ref)
    return key in {
        str(row.get("id", "")),
        str(row.get("包号", "")),
        str(row.get("采样包号", "")),
        str(row.get("package_no", "")),
    }


def _load_package(records: list[dict[str, Any]], ref: Any) -> dict[str, Any] | None:
    if ref is None:
        return records[0] if records else None
    return next((row for row in records if _match_package(row, ref)), None)


def _transect(pkg: dict[str, Any], code: str) -> dict[str, Any]:
    code = str(code or "A").strip().upper()
    for transect in pkg.get("transects", []):
        if str(transect.get("code") or transect.get("样带编号") or "").upper() == code:
            return transect
    raise RuleError(f"采样包 {pkg.get('包号')} 中不存在样带 {code}")


def _all_observations(pkg: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """返回 (transect, observation) 平铺列表。"""
    out: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for transect in pkg.get("transects", []):
        for obs in transect.get("observations", []):
            out.append((transect, obs))
    return out


def _event(pkg: dict[str, Any], kind: str, title: str, detail: str, actor: str = "", at: str | None = None) -> dict[str, Any]:
    event = {"at": at or now_text(), "type": kind, "title": title, "actor": actor, "detail": detail}
    pkg.setdefault("events", []).append(event)
    return event


def _classification_map(pkg: dict[str, Any]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for correction in pkg.get("boundary_corrections", []):
        for point, state in (correction.get("classifications") or {}).items():
            mapping[str(point)] = str(state)
    return mapping


# ──────────────────────────────────────────────────────────────────────────
# 事务骨架
# ──────────────────────────────────────────────────────────────────────────

def _mutate(ref: Any, mutate: Callable[[dict[str, Any], list[dict[str, Any]]], dict[str, Any]]) -> dict[str, Any]:
    with store.edit(MODULE):
        records = store.rows(MODULE)
        pkg = _load_package(records, ref)
        if pkg is None:
            return {"ok": False, "message": f"采样包 {ref} 不存在"}
        try:
            result = mutate(pkg, records)
        except RuleError as exc:
            return {"ok": False, "message": str(exc)}
        if not isinstance(result, dict):
            result = {"ok": True, "message": "操作完成"}
        result.setdefault("ok", True)
        result["package"] = pkg
        return result


def list_packages() -> list[dict[str, Any]]:
    return list(store.rows(MODULE))


def get_package(ref: Any) -> dict[str, Any] | None:
    return _load_package(store.rows(MODULE), ref)


def package_summary(pkg: dict[str, Any]) -> dict[str, Any]:
    observations = _all_observations(pkg)
    confirmed = [c for c in pkg.get("confirmations", [])]
    total_confirmed = sum(int(c.get("count") or 0) for c in confirmed)
    return {
        "id": pkg.get("id"),
        "包号": pkg.get("包号"),
        "package_no": pkg.get("package_no"),
        "名称": pkg.get("名称"),
        "调查区域": pkg.get("调查区域"),
        "目标物种": pkg.get("目标物种"),
        "status": pkg.get("status"),
        "回交状态": pkg.get("回交状态"),
        "样带数": len(pkg.get("transects", [])),
        "观察点总数": len(observations),
        "凭据总数": sum(1 for _t, o in observations if credential_valid(o.get("credential"))),
        "确认次数": len(confirmed),
        "累计确认数量": total_confirmed,
        "导出时间": pkg.get("导出时间"),
        "导出人": pkg.get("导出人"),
        "pending": pkg.get("pending", True),
    }


# ──────────────────────────────────────────────────────────────────────────
# 导出可回填采样包（JSON 外业文件 + CSV 凭据清单）
# ──────────────────────────────────────────────────────────────────────────

def _export_document(pkg: dict[str, Any]) -> dict[str, Any]:
    return {
        "format": PACKAGE_FORMAT,
        "package_format": "野生动物栖息地调查→种群普查 采样包（可回填）",
        "exported_at": now_text(),
        "instructions": [
            "1. 外业人员持本包到现场，按各样带当前路线核对采样资格与边界归属。",
            "2. 每个观察点必须记录现场实际时间、位置、数量、观测人，并取得现场签收凭据（签收编号/签收人/签收时间，状态已确认且未撤销）。",
            "3. 周三(2026-06-03)旧时段记录必须附带周三现场签收凭据；周四之后补填为周三但无凭据的记录不得计为旧时段采样。",
            "4. 周四(2026-06-04)边界更正后，样带A南段处于复查限制：再进南段须先复查；南段补采必须使用更正之后的新观察与新凭据，不得沿用 A-P3 周三观察。",
            "5. 回填按 包号+样带+观察点/凭据 幂等去重；同一包同一实地观察重复导入不会重复生成普查确认。",
            "6. 样带B尚未采样，只能登记B线自己的新观察，不得用A线记录回填。",
        ],
        "package": pkg,
    }


def _export_csv(pkg: dict[str, Any]) -> str:
    output = io.StringIO()
    output.write("﻿")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow([
        "包号", "样带", "分段", "观察点编号", "位置", "数量", "现场实际时间", "观测人",
        "签收编号", "签收人", "签收时间", "凭据状态", "凭据是否撤销", "边界归属",
        "是否可计入本期", "观察来源", "备注",
    ])
    for transect in pkg.get("transects", []):
        for obs in transect.get("observations", []):
            cred = obs.get("credential") or {}
            writer.writerow([
                pkg.get("包号", ""),
                obs.get("样带") or transect.get("code", ""),
                obs.get("分段") or "",
                obs.get("观察点编号") or obs.get("point_code", ""),
                obs.get("位置") or obs.get("location", ""),
                obs.get("数量") if obs.get("count") is not None else "",
                obs.get("现场实际时间") or obs.get("observed_at", ""),
                obs.get("观测人") or obs.get("observer", ""),
                cred.get("签收编号") or cred.get("credential_no", ""),
                cred.get("签收人") or cred.get("signer", ""),
                cred.get("签收时间") or cred.get("signed_at", ""),
                cred.get("凭据状态") or cred.get("status", ""),
                "是" if cred.get("revoked") else "否",
                obs.get("边界归属") or obs.get("boundary_state", ""),
                "是" if obs.get("eligible") else "否",
                obs.get("来源") or obs.get("origin", ""),
                obs.get("note") or obs.get("exclusion_reason", ""),
            ])
    return output.getvalue()


def export_package(ref: Any, fmt: str = "json") -> dict[str, Any]:
    fmt = (fmt or "json").lower()

    def mutate(pkg: dict[str, Any], _records: list[dict[str, Any]]) -> dict[str, Any]:
        pkg["export_count"] = int(pkg.get("export_count", 0)) + 1
        _event(pkg, "导出", "采样包导出",
               f"导出可供回填的采样包 {pkg.get('包号')}（{fmt} 格式，第 {pkg['export_count']} 次导出）。",
               str(pkg.get("导出人") or "栖息地组"))
        if fmt == "csv":
            body = _export_csv(pkg)
            filename = f"sampling-package-{pkg.get('包号')}.csv"
            media = "text/csv; charset=utf-8"
        else:
            body = json.dumps(_export_document(pkg), ensure_ascii=False, indent=2, default=str)
            filename = f"sampling-package-{pkg.get('包号')}.json"
            media = "application/json; charset=utf-8"
        return {"ok": True, "message": f"采样包 {pkg.get('包号')} 已导出（{fmt}）",
                "filename": filename, "media_type": media, "body": body, "format": fmt}

    result = _mutate(ref, mutate)
    return result


# ──────────────────────────────────────────────────────────────────────────
# 回填导入（幂等 + 凭据资格 + 样带隔离）
# ──────────────────────────────────────────────────────────────────────────

def _normalize_incoming(raw: dict[str, Any], *, force_transect: str | None = None,
                        force_segment: str | None = None, force_kind: str = "backfill") -> dict[str, Any]:
    point_code = str(pick(raw, "point_code", "point", "observation_point", "观察点编号", "点位编号", "观察点", "点位") or "").strip()
    if not point_code:
        raise RuleError("缺少观察点编号（point_code/观察点编号）")
    explicit_t = str(force_transect or pick(raw, "transect", "transect_code", "样带", "样带编号") or "").strip().upper()
    if explicit_t not in ("A", "B"):
        # 兼容只给点位编号的回填：A-xxx / B-xxx 前缀即样带归属。
        prefix = point_code.replace("_", "-").split("-", 1)[0].upper()
        explicit_t = prefix if prefix in ("A", "B") else explicit_t
    tcode = explicit_t
    if tcode not in ("A", "B"):
        raise RuleError("观察记录必须指定有效的样带编号（A 或 B，或使用 A-*/B-* 点位编号）")
    count = as_int(pick(raw, "count", "个体数", "数量", "目击数量"))
    if count is None or count < 0:
        raise RuleError(f"观察点 {point_code} 的数量无效（需要非负整数）")
    observed_at = str(pick(raw, "observed_at", "field_time", "现场实际时间", "观测时间", "采样时间", "实地时间") or "").strip()
    if not observed_at:
        raise RuleError(f"观察点 {point_code} 缺少现场实际时间")
    observer = str(pick(raw, "observer", "investigator", "观测人", "调查员", "采集人", "调查人") or "").strip()
    if not observer:
        raise RuleError(f"观察点 {point_code} 缺少观测人")
    cred = credential_of(raw)
    segment = str(force_segment or pick(raw, "segment_code", "segment", "分段", "区段") or "").strip()
    location = str(pick(raw, "location", "位置", "地点", "坐标", "location_desc") or point_code).strip()
    period = str(pick(raw, "period", "时段", "采样时段") or "").strip()
    boundary_state = str(pick(raw, "boundary_state", "boundary", "边界归属", "边界状态") or "").strip()
    return {
        "transect_code": tcode,
        "样带": tcode,
        "segment_code": segment,
        "分段": segment,
        "point_code": point_code,
        "观察点编号": point_code,
        "location": location,
        "位置": location,
        "latitude": raw.get("latitude") if isinstance(raw.get("latitude"), (int, float)) else _to_float(raw.get("latitude")),
        "longitude": raw.get("longitude") if isinstance(raw.get("longitude"), (int, float)) else _to_float(raw.get("longitude")),
        "count": count,
        "数量": count,
        "个体数": count,
        "observed_at": observed_at,
        "现场实际时间": observed_at,
        "observed_date": date_part(observed_at),
        "observer": observer,
        "观测人": observer,
        "调查员": observer,
        "period": period,
        "时段": period,
        "credential": cred,
        "boundary_state": boundary_state,
        "边界归属": boundary_state,
        "kind": force_kind,
    }


def _to_float(value: Any) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _is_wednesday_claim(obs: dict[str, Any], raw: dict[str, Any] | None = None) -> bool:
    if obs.get("observed_date") == WEDNESDAY:
        return True
    text = f"{obs.get('period','')} {obs.get('时段','')} {(raw or {}).get('period','') if raw else ''}"
    return ("周三" in text) or ("旧时段" in text) or ("旧路线" in text) or ("旧有效" in text)


def _find_observation(pkg: dict[str, Any], fingerprint: str | None = None,
                      point_code: str | None = None, credential_no: str | None = None) -> tuple[str, dict[str, Any], dict[str, Any]] | None:
    for transect, obs in _all_observations(pkg):
        if fingerprint and observation_fingerprint(obs) == fingerprint:
            return transect["code"], obs, transect
        if point_code and str(obs.get("point_code")) == str(point_code):
            return transect["code"], obs, transect
        cred = obs.get("credential") or {}
        if credential_no and str(cred.get("credential_no") or cred.get("签收编号") or "") == str(credential_no):
            return transect["code"], obs, transect
    return None


def _extract_records(payload: Any) -> list[dict[str, Any]] | None:
    """从多种请求形态中取出观察记录列表。

    支持：{observations:[...]} / records / items；单条观察对象；
    以及导出的采样包文档 {format, package:{transects:[{observations:[...]}]}}
    或直接提交的包聚合 {transects:[...]}（用于导出文件原样回导去重）。
    """
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if not isinstance(payload, dict):
        return None
    for key in ("observations", "records", "items", "obs"):
        value = payload.get(key)
        if isinstance(value, list):
            return [r for r in value if isinstance(r, dict)]
        if isinstance(value, dict):
            return [value]
    for container in (payload.get("package"), payload):
        if isinstance(container, dict) and isinstance(container.get("transects"), list):
            records: list[dict[str, Any]] = []
            for transect in container["transects"]:
                if isinstance(transect, dict) and isinstance(transect.get("observations"), list):
                    records.extend(o for o in transect["observations"] if isinstance(o, dict))
            if records:
                return records
    if any(k in payload for k in ("transect", "transect_code", "样带", "样带编号",
                                 "point_code", "观察点编号", "count", "数量")):
        return [payload]
    return None


def import_observations(ref: Any, payload: dict[str, Any]) -> dict[str, Any]:
    raw_records = _extract_records(payload)
    if not raw_records:
        return {"ok": False, "message": "未找到可导入的观察记录（需要 observations 数组、单条观察对象或导出的采样包文档）",
                "imported": [], "duplicates": [], "rejected": [], "counts": {"imported": 0, "duplicates": 0, "rejected": 0}}

    def mutate(pkg: dict[str, Any], _records: list[dict[str, Any]]) -> dict[str, Any]:
        imported: list[dict[str, Any]] = []
        duplicates: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        classification = _classification_map(pkg)
        fp_index = pkg.setdefault("idempotency", {}).setdefault("observations", {})

        for index, raw in enumerate(raw_records):
            if not isinstance(raw, dict):
                rejected.append({"index": index, "reason": "记录不是合法对象"})
                continue
            try:
                norm = _normalize_incoming(raw)
            except RuleError as exc:
                rejected.append({"index": index, "point_code": pick(raw, "point_code", "观察点编号"), "reason": str(exc)})
                pkg.setdefault("backfill_attempts", []).append({"at": now_text(), "raw": raw, "reason": str(exc)})
                continue

            pc = norm["point_code"]
            cred = norm["credential"]
            wednesday_claim = _is_wednesday_claim(norm, raw)

            # 1) 凭据资格：旧时段补填无凭据 → 不得算周三采到；任何计入项都必须有有效签收。
            if not credential_valid(cred):
                if wednesday_claim:
                    reason = (f"{pc} 自称周三（{WEDNESDAY}）旧时段采到，但提交时（周四更正之后）"
                              "没有已确认且未撤销的现场签收凭据，不能计为旧时段采样。")
                else:
                    reason = f"{pc} 缺少有效的现场签收凭据（签收编号/签收人/签收时间，且未撤销），不能作为普查采样凭据。"
                rejected.append({"index": index, "point_code": pc, "reason": reason})
                pkg.setdefault("backfill_attempts", []).append({"at": now_text(), "point_code": pc, "reason": reason, "raw": raw})
                continue

            fp = observation_fingerprint(norm)
            norm["fingerprint"] = fp

            # 身份命中（凭据号 / 指纹 / 点位编号），用于幂等与跨样带识别。
            owner = None
            if cred.get("credential_no"):
                owner = _find_observation(pkg, credential_no=cred["credential_no"])
            if owner is None:
                owner = _find_observation(pkg, fingerprint=fp)
            if owner is None:
                point_owner = _find_observation(pkg, point_code=pc)
                # 同点位但身份不同（凭据/时间/数量不同）不算同一观察。
                if point_owner is not None and observation_fingerprint(point_owner[1]) == fp:
                    owner = point_owner

            # 2) 跨样带隔离：记录身份属于另一条样带却要导入当前样带（典型：用 A 记录填 B）→ 拒绝。
            if owner is not None and owner[0] != norm["transect_code"]:
                owner_code, old_obs, _old_tran = owner
                reason = (f"记录 {pc} 的实地凭据/点位属于样带{owner_code}（{old_obs.get('point_code')}，"
                          f"{old_obs.get('count')}只，现场时间 {old_obs.get('observed_at')}），"
                          f"不能跨样带导入到样带{norm['transect_code']}；样带B尚未有人走过，不得用A的记录填满其样带。")
                rejected.append({"index": index, "point_code": pc, "transect": norm["transect_code"], "reason": reason})
                pkg.setdefault("backfill_attempts", []).append({"at": now_text(), "point_code": pc,
                                                                 "transect": norm["transect_code"], "reason": reason})
                continue

            # 3) 样带 B 专项隔离：即便身份未直接命中，也拦截 A 点位前缀/来源引用等照搬。
            if norm["transect_code"] == "B":
                cross_ref = pick(raw, "source_transect", "from_transect", "来源样带", "resample_of", "based_on", "source_observation")
                a_hits = [o for _t, o in _all_observations(pkg) if str(o.get("transect_code")) == "A"]
                copied = False
                detail = ""
                if str(cross_ref or "").upper() in ("A", "样带A", "A线"):
                    copied, detail = True, f"来源引用指向样带A（{cross_ref}）"
                if pc.startswith("A-") or pc in {o.get("point_code") for o in a_hits}:
                    copied, detail = True, f"观察点编号 {pc} 属于样带A"
                if cred.get("credential_no") and any(
                    (o.get("credential") or {}).get("credential_no") == cred["credential_no"] for o in a_hits
                ):
                    copied, detail = True, f"签收凭据 {cred['credential_no']} 属于样带A的周三观察"
                if any(observation_fingerprint(o) == fp for o in a_hits):
                    copied, detail = True, "实地观察指纹与样带A既有观察相同"
                if copied:
                    reason = f"样带B尚未有人走过，不能用样带A的记录（{detail}）回填B的样带。"
                    rejected.append({"index": index, "point_code": pc, "transect": "B", "reason": reason})
                    pkg.setdefault("backfill_attempts", []).append({"at": now_text(), "point_code": pc, "transect": "B", "reason": reason})
                    continue

            # 4) 幂等：同包 + 同一实地观察重复导入 → 命中既有记录，不新增、不产生普查确认。
            if owner is not None:
                tcode, old_obs, _tran = owner
                duplicates.append({
                    "index": index, "point_code": pc,
                    "observation_key": old_obs.get("observation_key"),
                    "transect_code": tcode,
                    "reason": "同一采样包内同一实地观察已存在，重复导入未新增记录、未产生新的普查确认",
                })
                fp_index[fp] = old_obs.get("observation_key", "")
                continue

            # 5) 边界归属：优先采用周四更正分类，其次载荷声明，默认包内边界。
            if not norm["boundary_state"]:
                norm["boundary_state"] = classification.get(pc, "边界内")
            norm["边界归属"] = norm["boundary_state"]
            norm["in_current_boundary"] = "外" not in norm["boundary_state"]
            norm["eligible"] = bool(credential_valid(cred) and norm["in_current_boundary"])
            norm["evidence_status"] = "现场凭据已确认且未撤销" if credential_valid(cred) else "凭据无效"
            norm["origin"] = pick(raw, "origin", "来源") or ("周三实采" if wednesday_claim and norm["observed_date"] == WEDNESDAY else "现场回填")
            norm["来源"] = norm["origin"]
            norm["kind"] = "wednesday_original" if (wednesday_claim and norm["observed_date"] == WEDNESDAY) else norm["kind"]
            norm["observation_key"] = f"OBS-{norm['transect_code']}-{pc}" if pc not in {
                o.get("point_code") for _t, o in _all_observations(pkg)
            } else f"OBS-{norm['transect_code']}-{pc}-{len(_all_observations(pkg)) + 1}"
            norm["imported_at"] = now_text()

            transect = _transect(pkg, norm["transect_code"])
            transect.setdefault("observations", []).append(norm)
            if not transect.get("walked"):
                transect["walked"] = True
                transect["sampled"] = True
                transect["sampled_by"] = norm["observer"]
                transect["sampled_at"] = norm["observed_date"]
            fp_index[fp] = norm["observation_key"]
            imported.append({"index": index, "point_code": pc, "transect": norm["transect_code"],
                             "observation_key": norm["observation_key"], "count": norm["count"],
                             "eligible": norm["eligible"], "boundary_state": norm["boundary_state"]})

        if imported:
            _event(pkg, "回填导入", "采样包回填观察导入",
                   f"导入 {len(imported)} 条现场观察：" + "、".join(f"{i['transect']}-{i['point_code']}({i['count']}只)" for i in imported)
                   + (f"；重复 {len(duplicates)} 条；拒绝 {len(rejected)} 条。" if (duplicates or rejected) else "。"),
                   str(pick(payload, "actor", "operator", "导入人") or "外业人员"))
        if rejected and not imported:
            _event(pkg, "回填核验", "回填记录资格核验未通过",
                   f"{len(rejected)} 条记录因凭据/样带隔离规则被拒绝，未计入采样结果。", "系统核验")

        ok = not rejected
        message = (
            f"导入完成：新增 {len(imported)} 条，重复跳过 {len(duplicates)} 条，拒绝 {len(rejected)} 条。"
        )
        if rejected:
            message += " 被拒原因见 rejected（无凭据的周三补填不计旧时段；A记录不得回填B）。"
        return {
            "ok": ok,
            "message": message,
            "imported": imported,
            "duplicates": duplicates,
            "rejected": rejected,
            "counts": {"imported": len(imported), "duplicates": len(duplicates), "rejected": len(rejected)},
        }

    return _mutate(ref, mutate)


# ──────────────────────────────────────────────────────────────────────────
# 回交
# ──────────────────────────────────────────────────────────────────────────

def handback(ref: Any, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload or {}

    def mutate(pkg: dict[str, Any], _records: list[dict[str, Any]]) -> dict[str, Any]:
        if pkg.get("handback"):
            hb = pkg["handback"]
            return {"ok": True, "message": f"采样包 {pkg.get('包号')} 已回交普查（{hb.get('at')}），重复回交未重复登记。",
                    "handback": hb}
        actor = str(pick(payload, "by", "actor", "回交人", "交回人") or "甲（野外调查员）")
        note = str(pick(payload, "note", "remark", "备注") or
                   "回交保留样带A原始观察与现场依据：周三现场签收凭据已确认且未撤销；周四下发的复查限制针对当前路线南段。")
        hb = {"at": now_text(), "by": actor, "note": note}
        pkg["handback"] = hb
        pkg["回交状态"] = "已回交"
        if pkg.get("status") in ("已导出", "待回交"):
            pkg["status"] = "已回交"
        _event(pkg, "回交", "采样包回交种群普查", note, actor)
        return {"ok": True, "message": "采样包已回交普查；A 的原始观察、周三现场凭据与边界更正/复查限制一并保留在详情页。",
                "handback": hb}

    return _mutate(ref, mutate)


# ──────────────────────────────────────────────────────────────────────────
# 边界更正（登记周四更正；种子已含场景更正，此接口保证流程可复放）
# ──────────────────────────────────────────────────────────────────────────

def apply_boundary_correction(ref: Any, payload: dict[str, Any]) -> dict[str, Any]:
    payload = payload or {}
    correction_id = str(pick(payload, "correction_id", "id", "更正编号") or f"BC-{datetime.now().strftime('%Y%m%d%H%M%S')}")

    def mutate(pkg: dict[str, Any], _records: list[dict[str, Any]]) -> dict[str, Any]:
        for existing in pkg.get("boundary_corrections", []):
            if existing.get("id") == correction_id:
                return {"ok": True, "message": f"边界更正 {correction_id} 已存在，未重复下发。", "correction": existing}
        classifications = payload.get("classifications") or payload.get("点位归属") or {}
        correction = {
            "id": correction_id,
            "type": "边界更正",
            "issued_at": str(pick(payload, "issued_at", "at", "下发时间") or now_text()),
            "date": date_part(pick(payload, "issued_at", "at", "下发时间") or now_text()),
            "issued_by": str(pick(payload, "issued_by", "from", "下发方") or "栖息地组"),
            "target_transect": str(pick(payload, "transect", "target_transect", "样带") or "A").upper(),
            "title": str(pick(payload, "title", "标题") or "样带边界更正"),
            "summary": str(pick(payload, "summary", "note", "说明") or ""),
            "classifications": classifications,
            "new_boundary_desc": str(pick(payload, "new_boundary", "新边界说明") or ""),
            "credential_effect": "更正不撤销既有现场签收凭据，原始观察保留。",
        }
        pkg.setdefault("boundary_corrections", []).append(correction)
        for transect, obs in _all_observations(pkg):
            state = classifications.get(obs.get("point_code")) or classifications.get(obs.get("观察点编号"))
            if state:
                obs["boundary_state"] = state
                obs["边界归属"] = state
                obs["in_current_boundary"] = "外" not in str(state)
                obs["eligible"] = bool(credential_valid(obs.get("credential")) and obs["in_current_boundary"])
                if not obs["in_current_boundary"]:
                    obs["exclusion_reason"] = f"边界更正 {correction_id} 认定该观察点落在本期范围之外；原现场凭据仍真实保留。"
        if payload.get("restriction", True):
            restriction = {
                "id": str(pick(payload.get("restriction") if isinstance(payload.get("restriction"), dict) else {},
                                 "id", "restriction_id") or f"RC-{correction_id[3:]}"),
                "type": "复查限制",
                "issued_at": correction["issued_at"],
                "issued_by": correction["issued_by"],
                "related_correction": correction_id,
                "target_transect": correction["target_transect"],
                "target_segment": str(pick(payload, "segment", "target_segment", "目标分段") or "南段"),
                "scope_text": str(pick(payload, "restriction_text", "限制说明") or "更正后再进目标分段须先复查"),
                "applies_to": "当前路线对应分段",
                "status": "生效中",
                "lifted_at": None,
                "lifted_by": None,
            }
            pkg.setdefault("restrictions", []).append(restriction)
            for task in pkg.get("review_tasks", []):
                if task.get("transect_code") == correction["target_transect"]:
                    task.setdefault("status", "待复核")
        _event(pkg, "边界更正", correction["title"], correction["summary"] or json.dumps(classifications, ensure_ascii=False),
               correction["issued_by"], correction["issued_at"])
        return {"ok": True, "message": f"边界更正 {correction_id} 已登记并更新点位归属与复查限制。", "correction": correction}

    return _mutate(ref, mutate)


# ──────────────────────────────────────────────────────────────────────────
# 复核员确认南段新边界 + 发出补采
# ──────────────────────────────────────────────────────────────────────────

def confirm_boundary(ref: Any, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload or {}
    reviewer = str(pick(payload, "reviewer", "confirmed_by", "复核员") or "复核员")
    at = str(pick(payload, "confirmed_at", "at") or now_text())
    new_boundary = str(pick(payload, "new_boundary", "note", "opinion", "复核意见")
                       or "按周四边界更正后的南段新界线完成边界复核，同意据此发出南段补采。")

    def mutate(pkg: dict[str, Any], _records: list[dict[str, Any]]) -> dict[str, Any]:
        transect = _transect(pkg, str(pick(payload, "transect", "样带") or "A"))
        review = transect.setdefault("boundary_review", {
            "task_id": "RS-A-SOUTH-01", "status": "待复核", "new_boundary_confirmed": False,
            "review_complete": False, "confirmed_by": None, "confirmed_at": None,
            "new_boundary": None, "resample_observation_key": None,
        })
        task = next((t for t in pkg.get("review_tasks", [])
                     if t.get("id") == review.get("task_id") or (t.get("transect_code") == transect["code"] and t.get("segment_code") == "南段")), None)
        if review.get("new_boundary_confirmed"):
            return {"ok": True,
                    "message": f"南段新边界已于 {review.get('confirmed_at')} 由 {review.get('confirmed_by')} 确认，补采任务状态：{task.get('status') if task else '—'}，未重复下发。",
                    "review": review, "task": task}
        review["new_boundary_confirmed"] = True
        review["confirmed_by"] = reviewer
        review["confirmed_at"] = at
        review["new_boundary"] = new_boundary
        review["status"] = "新边界已确认"
        if task:
            task["status"] = "待补采"
            task["reviewer"] = reviewer
            task["confirmed_at"] = at
            task["new_boundary"] = new_boundary
        for restriction in pkg.get("restrictions", []):
            if (restriction.get("target_transect") == transect["code"]
                    and restriction.get("target_segment") == "南段" and restriction.get("status") == "生效中"):
                restriction["status"] = "新边界已确认·补采已发出"
                restriction["lifted_at"] = at
                restriction["lifted_by"] = reviewer
        for seg in transect.get("segments", []):
            if seg.get("code") == "南段":
                seg["boundary_state"] = "新边界已确认·待补采"
        _event(pkg, "边界复核", "复核员确认南段新边界并发出补采",
               f"{reviewer} 确认 {transect['code']} 南段新边界：{new_boundary} 补采任务 {task.get('id') if task else ''} 已从原包发出，外业可在原包办理。",
               reviewer, at)
        return {"ok": True, "message": "南段新边界已确认，补采任务已发出；外业人员可从原包提交新的补采观察。",
                "review": review, "task": task}

    return _mutate(ref, mutate)


# ──────────────────────────────────────────────────────────────────────────
# 外业提交南段补采（严防周三 A-P3 冒充）
# ──────────────────────────────────────────────────────────────────────────

def submit_resample(ref: Any, payload: dict[str, Any]) -> dict[str, Any]:
    payload = payload or {}

    def mutate(pkg: dict[str, Any], _records: list[dict[str, Any]]) -> dict[str, Any]:
        transect = _transect(pkg, str(pick(payload, "transect", "样带") or "A"))
        if transect["code"] != "A":
            raise RuleError("当前补采流程针对样带A南段；样带B尚未采样，应通过回填导入登记B线自己的观察。")
        review = transect.get("boundary_review") or {}
        if not review.get("new_boundary_confirmed"):
            raise RuleError("南段新边界尚未经复核员确认并发出补采，不能提交补采结果（请先由复核员执行“确认南段新边界”）。")

        old_obs = [o for _t, o in _all_observations(pkg)]
        old_keys = {o.get("observation_key") for o in old_obs}
        old_points = {str(o.get("point_code")) for o in old_obs}
        old_cred_nos = {(o.get("credential") or {}).get("credential_no") for o in old_obs}
        old_fps = {observation_fingerprint(o) for o in old_obs}
        p3 = next((o for o in old_obs if o.get("point_code") == "A-P3"), None)

        # 守卫 1：显式引用周三旧观察作为补采来源 → 拒绝。
        for ref_key in ("source_observation", "resample_of", "based_on", "original_observation",
                        "source_point", "replaces", "原观察", "补采来源"):
            ref_value = payload.get(ref_key)
            if ref_value not in (None, ""):
                token = str(ref_value)
                hit = next((o for o in old_obs if token in (
                    str(o.get("observation_key")), str(o.get("point_code")), str(o.get("id")),
                    str((o.get("credential") or {}).get("credential_no") or ""))), None)
                if hit is not None:
                    raise RuleError(
                        f"补采结果不能引用周三旧观察 {hit.get('point_code')}（{hit.get('count')}只，"
                        f"现场时间 {hit.get('observed_at')}）作为补采；第三处周三观察不得冒充补采结果。")

        try:
            norm = _normalize_incoming(payload, force_transect="A", force_segment="南段", force_kind="resample")
        except RuleError:
            raise
        pc = norm["point_code"]
        cred = norm["credential"]

        # 守卫 2：沿用旧观察点编号（尤其 A-P3）→ 拒绝。
        if pc in old_points:
            raise RuleError(
                f"补采必须使用南段新边界下的新观察点编号；{pc} 是周三已有观察点"
                + (f"（即越界的第三处 A-P3，3只，凭据 { (p3 or {}).get('credential',{}).get('credential_no') }）" if pc == "A-P3" else "")
                + "，不能把周三观察当作补采结果。")

        # 守卫 3：沿用周三签收凭据号 → 拒绝。
        if cred.get("credential_no") and cred["credential_no"] in old_cred_nos:
            raise RuleError(f"签收凭据 {cred['credential_no']} 是周三现场凭据，不能作为补采凭据；补采须取得新的现场签收。")

        # 守卫 4：与任一旧观察指纹相同（同凭据/同身份）→ 拒绝。
        fp = observation_fingerprint(norm)
        if fp in old_fps:
            raise RuleError("补采记录与周三某条实地观察指纹完全相同，属于重复提交旧观察，不能计为补采结果。")

        # 守卫 5：现场时间必须在周四边界更正之后（不得是周三）。
        if date_part(norm["observed_at"]) < THURSDAY:
            raise RuleError(
                f"补采的现场实际时间为 {norm['observed_at']}，早于/等于周四边界更正（{THURSDAY}）；"
                "补采必须是周四更正之后在南段新边界上的新实地观察，不能沿用周三 A-P3 记录。")

        # 守卫 6：补采凭据本身必须有效。
        if not credential_valid(cred):
            raise RuleError("补采记录缺少已确认且未撤销的新现场签收凭据（签收编号/签收人/签收时间）。")

        norm["fingerprint"] = fp
        norm["boundary_state"] = str(payload.get("boundary_state") or "边界内（南段新边界）")
        norm["边界归属"] = norm["boundary_state"]
        norm["in_current_boundary"] = True
        norm["eligible"] = True
        norm["evidence_status"] = "补采新凭据已确认且未撤销"
        norm["origin"] = "南段补采"
        norm["来源"] = "南段新边界补采（原包办理）"
        norm["is_resample"] = True
        task_id = review.get("task_id") or "RS-A-SOUTH-01"
        norm["resample_task_id"] = task_id
        norm["observation_key"] = f"OBS-A-RESAMPLE-{len(transect.get('observations', [])) + 1}"
        norm["imported_at"] = now_text()
        transect.setdefault("observations", []).append(norm)

        review["status"] = "复核齐备"
        review["review_complete"] = True
        review["resample_observation_key"] = norm["observation_key"]
        task = next((t for t in pkg.get("review_tasks", []) if t.get("id") == task_id), None)
        if task:
            task["status"] = "已完成"
            task["result_observation_key"] = norm["observation_key"]
            task["completed_at"] = now_text()
        for seg in transect.get("segments", []):
            if seg.get("code") == "南段":
                seg["boundary_state"] = "新边界已确认·补采已完成"
                seg["point_codes"] = sorted(set(seg.get("point_codes", []) + [pc]))
        _event(pkg, "补采", "外业从原包提交A南段补采结果",
               f"新观察点 {pc}：{norm['count']}只，现场时间 {norm['observed_at']}，"
               f"新签收凭据 {cred['credential_no']}（{cred['signer']}）；与周三 A-P3 记录明确区分。",
               norm["observer"])
        return {"ok": True,
                "message": f"南段补采 {pc}（{norm['count']}只）已从原包登记，南段边界复核齐备，样带A现在可整条采用。",
                "observation": norm, "review": review, "task": task}

    return _mutate(ref, mutate)


# ──────────────────────────────────────────────────────────────────────────
# 普查确认镜像到 population_census（同事务、幂等）
# ──────────────────────────────────────────────────────────────────────────

def _mirror_census(pkg: dict[str, Any], confirmation: dict[str, Any], actor: str) -> dict[str, Any]:
    census_rows = store.rows("population_census")
    census_id = max((int(r.get("id", 0)) for r in census_rows), default=0) + 1
    locations = confirmation.get("locations", [])
    loc_text = "；".join(f"{loc.get('point_code')} {loc.get('location')} {loc.get('count')}只" for loc in locations)
    row = {
        "id": census_id,
        "status": "已确认",
        "pending": False,
        "abnormal": False,
        "普查区域": f"{pkg.get('调查区域', '')}·样带{confirmation.get('transect_code')}·{confirmation.get('segment_scope', '')}".strip("·"),
        "目标物种": pkg.get("目标物种", "样带目标物种"),
        "调查方法": "样线法·采样包交接回填",
        "目击数量": confirmation["count"],
        "置信区间": "95%",
        "普查人": actor,
        "普查日期": now_text()[:10],
        "备注说明": (f"由采样包 {pkg.get('包号')} {confirmation.get('kind')} 生成本期普查确认："
                   f"仅确认 {confirmation['count']} 只、{len(locations)} 处位置。位置：{loc_text}"),
        # 交接追溯字段（详情页回查包号与现场实际时间）
        "来源": MODULE,
        "采样包号": pkg.get("包号"),
        "包号": pkg.get("包号"),
        "采样包ID": pkg.get("id"),
        "样带编号": confirmation.get("transect_code"),
        "采用方式": confirmation.get("kind"),
        "确认范围": confirmation.get("scope"),
        "确认数量": confirmation["count"],
        "位置明细": locations,
        "现场时间清单": [{"观察点": loc.get("point_code"), "现场实际时间": loc.get("observed_at"),
                       "观测人": loc.get("observer"), "签收编号": loc.get("credential_no")} for loc in locations],
        "普查确认ID": confirmation.get("id"),
        "幂等键": confirmation.get("idempotency_key"),
    }
    census_rows.append(row)
    store.write_module("population_census", census_rows)
    return row


def _location_brief(obs: dict[str, Any]) -> dict[str, Any]:
    cred = obs.get("credential") or {}
    return {
        "point_code": obs.get("point_code") or obs.get("观察点编号"),
        "location": obs.get("location") or obs.get("位置"),
        "count": int(obs.get("count") or 0),
        "observed_at": obs.get("observed_at") or obs.get("现场实际时间"),
        "observer": obs.get("observer") or obs.get("观测人"),
        "credential_no": cred.get("credential_no") or cred.get("签收编号"),
        "credential_status": cred.get("status") or cred.get("凭据状态"),
        "segment": obs.get("segment_code") or obs.get("分段"),
        "boundary_state": obs.get("boundary_state") or obs.get("边界归属"),
        "observation_key": obs.get("observation_key"),
    }


def _build_confirmation(pkg: dict[str, Any], transect: dict[str, Any], mode: str,
                        selected: list[dict[str, Any]], excluded: list[dict[str, Any]],
                        actor: str, scope_label: str, scope_text: str) -> dict[str, Any]:
    conf_id = max((int(c.get("id", 0)) for c in pkg.get("confirmations", [])), default=0) + 1
    keys = sorted(str(o.get("observation_key") or o.get("point_code")) for o in selected)
    key = f"{mode}:{pkg.get('包号')}:{transect.get('code')}:{','.join(keys)}"
    return {
        "id": conf_id,
        "idempotency_key": key,
        "kind": "分段采用" if mode == "segmented" else "整条采用",
        "mode": mode,
        "package_id": pkg.get("id"),
        "package_no": pkg.get("包号"),
        "包号": pkg.get("包号"),
        "transect_code": transect.get("code"),
        "样带编号": transect.get("code"),
        "segment_scope": scope_label,
        "scope": scope_text,
        "status": "已确认",
        "adopted_by": actor,
        "adopted_at": now_text(),
        "count": sum(int(o.get("count") or 0) for o in selected),
        "point_count": len(selected),
        "locations": [_location_brief(o) for o in selected],
        "observation_keys": keys,
        "excluded": [
            {"point_code": o.get("point_code"), "count": int(o.get("count") or 0),
             "observed_at": o.get("observed_at"), "reason": o.get("exclusion_reason") or "不在本期边界/凭据不合格"}
            for o in excluded
        ],
        "census_record_id": None,
    }


def adopt_segmented(ref: Any, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload or {}
    actor = str(pick(payload, "adopted_by", "actor", "approver", "普查负责人") or "普查负责人")
    tcode = str(pick(payload, "transect", "样带", "transect_code") or "A").strip().upper()
    raw_codes = payload.get("point_codes") or payload.get("points") or payload.get("location_codes") \
        or payload.get("observation_keys") or payload.get("selected")
    codes: list[str] = []
    if isinstance(raw_codes, list):
        for item in raw_codes:
            if isinstance(item, dict):
                codes.append(str(pick(item, "point_code", "observation_key", "观察点编号") or ""))
            else:
                codes.append(str(item))
    codes = [c for c in codes if c]

    def mutate(pkg: dict[str, Any], _records: list[dict[str, Any]]) -> dict[str, Any]:
        transect = _transect(pkg, tcode)
        observations = transect.get("observations", [])
        if codes:
            selected = [o for o in observations
                        if str(o.get("point_code")) in codes or str(o.get("observation_key")) in codes]
            missing = [c for c in codes if not any(
                str(o.get("point_code")) == c or str(o.get("observation_key")) == c for o in observations)]
            if missing:
                raise RuleError(f"样带{transect['code']}上找不到观察点：{'、'.join(missing)}")
        else:
            # 默认：边界内 + 凭据有效 的全部既有定位点（种子场景即北段 A-P1、A-P2 两处）。
            selected = [o for o in observations if o.get("eligible") and credential_valid(o.get("credential"))]
        if not selected:
            raise RuleError(f"样带{transect['code']}当前没有“在本期边界内且现场凭据有效”的定位观察点，无法分段采用；"
                            "样带B尚未采样时不得用A的记录代替。")

        for obs in selected:
            if not credential_valid(obs.get("credential")):
                raise RuleError(f"观察点 {obs.get('point_code')} 的现场凭据无效或已撤销，不能采用。")
            if not obs.get("in_current_boundary") or "外" in str(obs.get("boundary_state", "")):
                raise RuleError(
                    f"观察点 {obs.get('point_code')}（{obs.get('count')}只）属于周四更正划出的越界点，"
                    "南段边界复核完成前不能并入本期确认；不得把 A-P1/A-P2/A-P3 三处合为本期 13 只。")

        segments = sorted({str(o.get("segment_code") or o.get("分段") or "") for o in selected if o.get("segment_code") or o.get("分段")})
        scope_label = "/".join(segments) if segments else "选定分段"
        scope_text = f"样带{transect['code']} {scope_label} 边界内定位点分段采用（仅 {len(selected)} 处）"
        confirmation = _build_confirmation(pkg, transect, "segmented", selected,
                                          [o for o in observations if o not in selected],
                                          actor, scope_label, scope_text)
        existing = next((c for c in pkg.get("confirmations", []) if c.get("idempotency_key") == confirmation["idempotency_key"]), None)
        if existing is not None:
            return {"ok": True, "message": f"相同分段采用已存在（确认#{existing['id']}，{existing['count']}只），重复请求未重复生成普查确认。",
                    "confirmation": existing, "census_record_id": existing.get("census_record_id"), "idempotent": True}

        pkg.setdefault("confirmations", []).append(confirmation)
        census_row = _mirror_census(pkg, confirmation, actor)
        confirmation["census_record_id"] = census_row["id"]
        transect["adoption"] = {"mode": "分段采用", "confirmation_id": confirmation["id"],
                                "point_codes": [loc["point_code"] for loc in confirmation["locations"]],
                                "count": confirmation["count"], "adopted_by": actor, "adopted_at": confirmation["adopted_at"]}
        pkg["status"] = "分段采用"
        pkg["回交状态"] = "已回交"
        pkg["已确认数量"] = sum(int(c.get("count") or 0) for c in pkg["confirmations"])
        _event(pkg, "分段采用", f"普查负责人准分段采用样带{transect['code']} {scope_label}",
               f"仅确认 {confirmation['count']} 只及 {confirmation['point_count']} 处位置："
               + "、".join(f"{l['point_code']}={l['count']}只@{l['observed_at']}" for l in confirmation["locations"])
               + "；越界的 A-P3(3只) 未并入。", actor, confirmation["adopted_at"])
        return {"ok": True,
                "message": f"已准分段采用：普查仅确认 {confirmation['count']} 只及其 {confirmation['point_count']} 处位置（{ '、'.join(l['point_code'] for l in confirmation['locations']) }）。",
                "confirmation": confirmation, "census_record": census_row}

    return _mutate(ref, mutate)


def adopt_whole(ref: Any, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload or {}
    actor = str(pick(payload, "adopted_by", "actor", "approver", "普查负责人") or "普查负责人")
    tcode = str(pick(payload, "transect", "样带", "transect_code") or "A").strip().upper()

    def mutate(pkg: dict[str, Any], _records: list[dict[str, Any]]) -> dict[str, Any]:
        transect = _transect(pkg, tcode)
        review = transect.get("boundary_review") or {}
        task = next((t for t in pkg.get("review_tasks", []) if t.get("id") == review.get("task_id")), None)
        ready = bool(review.get("new_boundary_confirmed") and review.get("review_complete")
                     and review.get("resample_observation_key")
                     and (not task or task.get("status") == "已完成"))
        if not ready:
            reasons = []
            if not review.get("new_boundary_confirmed"):
                reasons.append("复核员尚未确认南段新边界")
            if not review.get("review_complete") or not review.get("resample_observation_key"):
                reasons.append("南段补采尚未提交、边界复核未齐备")
            raise RuleError(
                f"样带{transect['code']}整条采用条件未满足（{'；'.join(reasons)}）。"
                "未复查前无论整条还是分段，都不能把 A-P1(4只)、A-P2(6只)、A-P3(3只) 三处合为本期 13 只；"
                "可先对边界内两处做分段采用，或待南段边界复核齐备后再整条采用。")

        observations = transect.get("observations", [])
        selected = [o for o in observations if o.get("eligible") and credential_valid(o.get("credential"))]
        if not selected:
            raise RuleError(f"样带{transect['code']}没有可整条采用的有效观察。")
        excluded = [o for o in observations if o not in selected]
        scope_text = (f"样带{transect['code']}整条采用：北段边界内周三两处原始凭据 + 南段新边界补采；"
                      "周三越界点 A-P3 原始观察保留但不计入本期。")
        confirmation = _build_confirmation(pkg, transect, "whole", selected, excluded,
                                          actor, "全条（北段+南段新边界）", scope_text)
        existing = next((c for c in pkg.get("confirmations", []) if c.get("idempotency_key") == confirmation["idempotency_key"]), None)
        if existing is not None:
            return {"ok": True, "message": f"相同整条采用已存在（确认#{existing['id']}，{existing['count']}只），重复请求未重复生成普查确认。",
                    "confirmation": existing, "census_record_id": existing.get("census_record_id"), "idempotent": True}

        pkg.setdefault("confirmations", []).append(confirmation)
        census_row = _mirror_census(pkg, confirmation, actor)
        confirmation["census_record_id"] = census_row["id"]
        transect["adoption"] = {"mode": "整条采用", "confirmation_id": confirmation["id"],
                                "point_codes": [loc["point_code"] for loc in confirmation["locations"]],
                                "count": confirmation["count"], "adopted_by": actor, "adopted_at": confirmation["adopted_at"]}
        pkg["status"] = "整条采用"
        pkg["回交状态"] = "已回交"
        pkg["已确认数量"] = sum(int(c.get("count") or 0) for c in pkg["confirmations"])
        _event(pkg, "整条采用", f"普查负责人在边界复核齐备后整条采用样带{transect['code']}",
               f"本期确认 {confirmation['count']} 只、{confirmation['point_count']} 处位置；"
               f"越界周三点 A-P3(3只) 仅作原始依据保留，未计入。", actor, confirmation["adopted_at"])
        return {"ok": True,
                "message": f"边界复核齐备，已整条采用样带{transect['code']}：本期确认 {confirmation['count']} 只、{confirmation['point_count']} 处位置。",
                "confirmation": confirmation, "census_record": census_row}

    return _mutate(ref, mutate)


def reset_packages() -> dict[str, Any]:
    """恢复内置场景种子（仅供环境重置/自检使用），同时清理本特性镜像的普查行。"""
    with store.edit(MODULE):
        records = store.rows(MODULE)
        records.clear()
        records.extend(copy.deepcopy(SEED_ROWS[MODULE]))
        census_rows = store.rows("population_census")
        kept = [r for r in census_rows if r.get("来源") != MODULE]
        if len(kept) != len(census_rows):
            store.write_module("population_census", kept)
    return {"ok": True, "message": "采样包场景已重置为初始种子状态", "packages": package_summary_list()}


def package_summary_list() -> list[dict[str, Any]]:
    return [package_summary(pkg) for pkg in list_packages()]


# ──────────────────────────────────────────────────────────────────────────
# 通用模块服务注册（/api/sampling_package 通用资源路由与工作台动作）
# ──────────────────────────────────────────────────────────────────────────

def build_package_skeleton(values: dict[str, Any], package_id: int) -> dict[str, Any]:
    package_no = str(values.get("包号") or values.get("package_no") or f"SP-NEW-{package_id:04d}").strip()
    return {
        "id": package_id,
        "status": "已导出",
        "pending": True,
        "abnormal": False,
        "包号": package_no,
        "采样包号": package_no,
        "package_no": package_no,
        "名称": str(values.get("名称") or "新建采样交接包"),
        "调查区域": str(values.get("调查区域") or ""),
        "目标物种": str(values.get("目标物种") or ""),
        "调查方法": str(values.get("调查方法") or "样线法"),
        "调查周期": str(values.get("调查周期") or ""),
        "导出时间": now_text(),
        "导出人": str(values.get("导出人") or ""),
        "回交状态": "待回交",
        "样带数": 2,
        "观察点总数": 0,
        "现场凭据总数": 0,
        "负责人": str(values.get("负责人") or "普查负责人"),
        "备注说明": str(values.get("备注说明") or ""),
        "export_count": 0,
        "handback": None,
        "idempotency": {"observations": {}, "confirmations": {}},
        "confirmations": [],
        "backfill_attempts": [],
        "transects": [
            {"code": "A", "样带编号": "A", "name": "样带A", "walked": False, "sampled": False,
             "segments": [{"code": "全线", "name": "A全线", "boundary_state": "待采样", "point_codes": []}],
             "observations": [], "boundary_review": None, "adoption": None},
            {"code": "B", "样带编号": "B", "name": "样带B", "walked": False, "sampled": False,
             "segments": [{"code": "全线", "name": "B全线", "boundary_state": "待采样", "point_codes": []}],
             "observations": [], "boundary_review": None, "adoption": None},
        ],
        "boundary_corrections": [],
        "restrictions": [],
        "review_tasks": [],
        "events": [{"at": now_text(), "type": "导出", "title": "采样包登记导出", "actor": str(values.get("导出人") or ""),
                    "detail": f"新建采样包 {package_no}，含 A、B 两条样带。"}],
    }


class SamplingPackageService(BaseModuleService):
    MODULE = MODULE
    ENTITY = "采样包"
    LIST_FIELDS = ["包号", "名称", "调查区域", "目标物种", "调查周期", "导出人", "导出时间",
                   "回交状态", "样带数", "观察点总数", "备注说明"]
    REQUIRED_FIELDS = ["包号"]
    STATUS_ORDER = ["已导出", "待回交", "已回交", "分段采用", "整条采用"]
    ACTION_RULES = {}

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [f for f in self.REQUIRED_FIELDS if not str(values.get(f, "")).strip()]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        entry = build_package_skeleton(values, max((int(r.get("id", 0)) for r in rows), default=0) + 1)
        rows.append(entry)
        return entry, []

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        pkg = get_package(entry_id)
        if pkg is None:
            return None, f"采样包 {entry_id} 不存在或已归档"
        act = action.strip()
        if act in ("导出采样包", "导出采样包文件", "导出"):
            result = export_package(entry_id, "json")
            if not result.get("ok"):
                return None, result["message"]
            return get_package(entry_id), result["message"]
        if act in ("回交普查", "回交采样包", "回交"):
            result = handback(entry_id, {})
            return (get_package(entry_id) if result.get("ok") else None), result["message"]
        if act in ("分段采用", "分段采用边界内两处", "准分段采用", "分段确认"):
            result = adopt_segmented(entry_id, {})
            return (get_package(entry_id) if result.get("ok") else None), result["message"]
        if act in ("整条采用", "整条采用样带", "整条确认"):
            result = adopt_whole(entry_id, {})
            return (get_package(entry_id) if result.get("ok") else None), result["message"]
        if act in ("确认南段新边界", "确认新边界", "复核确认新边界", "确认边界并发出补采"):
            result = confirm_boundary(entry_id, {"reviewer": "复核员"})
            return (get_package(entry_id) if result.get("ok") else None), result["message"]
        if act in ("提交补采", "提交南段补采"):
            return None, "提交补采需要携带新观察与签收凭据，请调用 POST /api/sampling-packages/{id}/resample"
        return None, f"动作「{act}」不属于{self.MODULE}可执行范围；结构化工作流请使用 /api/sampling-packages 接口"

    def domain_snapshot(self) -> dict[str, Any]:
        packages = list_packages()
        return {
            "module": self.MODULE,
            "entity": self.ENTITY,
            "artifact": "采样包交接记录",
            "count": len(packages),
            "by_status": {status: sum(1 for p in packages if p.get("status") == status) for status in self.STATUS_ORDER},
            "abnormal": sum(1 for p in packages if p.get("abnormal")),
        }
