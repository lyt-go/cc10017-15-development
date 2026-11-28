"""容器交割账领域服务。

业务背景
--------
岩样送鉴定与土样送检共用同一个留样容器。一个箱位里可以分格存放多件不同样品，
但「公用取样托位」同一时间只能由一件样品借用。没有交割账时，送检老师借箱
不知道还有哪一件必须留存，归还少返一件也容易被批次重算成全箱归还。

本服务维护两张台账：
  * ``container_handover``：逐件样品的交割账（留样、复核、托位、发样、归还）
  * ``container_slot``：项目 + 钻孔 + 箱位 维度的托位与调阅状态

关键约束
--------
1. 交割范围只认 (项目编号, 钻孔编号, 箱位编号) 三元组，绝不按箱位名称释放。
2. 同一箱位不能出现「托位可分配 + 调阅生效」并存的记录。
3. 同一笔归还按归还流水幂等，箱位只结算一次。
4. 少返一件就是部分归还，批次重算只累加实际归还明细，不会补成全箱归还。
5. 任何未返还实物都能通过原始取样孔追溯。
"""
from __future__ import annotations

import threading
from datetime import datetime
from typing import Any

from app.errors import DomainError
from app.services.base import BaseModuleService
from app.store import store

HANDOVER = "container_handover"
SLOT = "container_slot"

SCOPE_FIELDS = ("项目编号", "钻孔编号", "箱位编号")

# 不参与汇总的台账字段，避免把台账本身的流程字段当成样品字段展示
_LIST_FIELDS = [
    "交割单号", "项目编号", "钻孔编号", "箱位编号", "存放格",
    "样品编号", "样品类型", "委托环节", "原始取样孔", "取样深度(m)",
    "留存件数", "已返还件数", "借箱人", "接单人",
    "托位状态", "调阅状态", "送检确认", "复核状态", "清点状态",
    "实物交接", "备注说明",
]

# 归还结算与托位变更必须串行，FastAPI 同步路由跑在线程池里，需显式加锁。
_LOCK = threading.RLock()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _scope_of(row: dict[str, Any]) -> tuple[str, str, str]:
    return tuple(str(row.get(field, "")).strip() for field in SCOPE_FIELDS)  # type: ignore[return-value]


def _require_scope(scope: dict[str, Any]) -> tuple[str, str, str]:
    """交割范围必须同时给出项目、钻孔、箱位三个键。"""
    values = tuple(str(scope.get(field) or "").strip() for field in SCOPE_FIELDS)
    missing = [
        field for field, value in zip(SCOPE_FIELDS, values) if not value
    ]
    if missing:
        raise DomainError(
            "交割范围必须同时限定项目编号、钻孔编号和箱位编号，"
            f"缺少：{'、'.join(missing)}；不能凭箱位名称释放",
            {"交割范围完整": False, "缺少范围字段": missing},
        )
    return values  # type: ignore[return-value]


def _resolve_scope(
    row: dict[str, Any], values: dict[str, Any],
) -> tuple[str, str, str]:
    """调用方给了范围就三键齐全，且必须与交割单一致；未给则沿用交割单范围。"""
    supplied = {
        field: values.get(field)
        for field in SCOPE_FIELDS
        if str(values.get(field) or "").strip()
    }
    if supplied:
        if len(supplied) != len(SCOPE_FIELDS):
            return _require_scope(supplied)
        scope = _require_scope(supplied)
        if scope != _scope_of(row):
            raise DomainError(
                "交割范围与交割单不一致；不能凭箱位名称跨项目释放同号箱",
                {
                    "交割范围": dict(zip(SCOPE_FIELDS, scope)),
                    "交割单范围": dict(zip(SCOPE_FIELDS, _scope_of(row))),
                },
            )
        return scope
    return _scope_of(row)


def _handovers() -> list[dict[str, Any]]:
    return store.ledger_rows(HANDOVER)


def _slots() -> list[dict[str, Any]]:
    return store.ledger_rows(SLOT)


def _find_handover(entry_id: int) -> dict[str, Any] | None:
    return store.find_ledger(HANDOVER, entry_id)


def _find_slot(scope: tuple[str, str, str]) -> dict[str, Any] | None:
    for slot in _slots():
        if _scope_of(slot) == scope:
            return slot
    return None


def _require_slot(row: dict[str, Any]) -> dict[str, Any]:
    slot = _find_slot(_scope_of(row))
    if slot is None:
        raise DomainError(
            "未找到该箱位的托位台账，需先建立箱位",
            {"交割范围": dict(zip(SCOPE_FIELDS, _scope_of(row)))},
        )
    return slot


def _slot_consistent(slot: dict[str, Any]) -> bool:
    """可分配的托位不允许同时存在生效调阅。"""
    return not (
        str(slot.get("托位状态")) == "可分配"
        and str(slot.get("调阅状态")) == "生效"
    )


def _assert_slot_consistent(slot: dict[str, Any]) -> None:
    if not _slot_consistent(slot):
        raise DomainError(
            "箱位状态冲突：同一箱位不能一边记成可分配、一边还有一笔生效调阅",
            {
                "箱位状态一致": False,
                "托位状态": slot.get("托位状态"),
                "调阅状态": slot.get("调阅状态"),
                "调阅交割单号": slot.get("调阅交割单号"),
                "交割范围": dict(zip(SCOPE_FIELDS, _scope_of(slot))),
            },
        )


def _slot_holder(slot: dict[str, Any]) -> dict[str, Any] | None:
    handover_no = str(slot.get("占用交割单号") or slot.get("调阅交割单号") or "")
    if not handover_no:
        return None
    for row in _handovers():
        if row.get("交割单号") == handover_no:
            return row
    return None


def _occupy_slot(slot: dict[str, Any], row: dict[str, Any], operator: str) -> None:
    """占用托位时同步写入生效调阅，保持两个状态一致。"""
    slot["托位状态"] = "已占用"
    slot["占用样品编号"] = row.get("样品编号", "")
    slot["占用交割单号"] = row.get("交割单号", "")
    slot["占用经办人"] = operator
    slot["调阅状态"] = "生效"
    slot["调阅交割单号"] = row.get("交割单号", "")
    slot["调阅经办人"] = operator


def _free_slot(slot: dict[str, Any]) -> None:
    """释放托位时同步结束调阅，避免留下半套状态。"""
    slot["托位状态"] = "可分配"
    slot["占用样品编号"] = ""
    slot["占用交割单号"] = ""
    slot["占用经办人"] = ""
    slot["调阅状态"] = "无"
    slot["调阅交割单号"] = ""
    slot["调阅经办人"] = ""


def _remaining(row: dict[str, Any]) -> int:
    return max(_as_int(row.get("留存件数")) - _as_int(row.get("已返还件数")), 0)


def _release_receipt(row: dict[str, Any], operator: str) -> dict[str, Any]:
    """提交复核时计算释放结果：只有实物全部返还才算释放完成。"""
    remaining = _remaining(row)
    done = remaining == 0
    slot = _find_slot(_scope_of(row))
    if done:
        row["托位状态"] = "已释放"
        if slot is not None and slot.get("占用交割单号") == row.get("交割单号"):
            _free_slot(slot)
    return {
        "释放是否完成": done,
        "未返还件数": remaining,
        "原始取样孔": row.get("原始取样孔", ""),
        "交割范围": dict(zip(SCOPE_FIELDS, _scope_of(row))),
        "经手人": operator,
        "下一步": (
            "实物已全部返还，托位可释放"
            if done else
            "实物尚未返还，托位仍占用；可申请占用公用托位进行清点，清点回复前不要重复释放"
        ),
    }


def _retained_summary(scope: tuple[str, str, str]) -> list[dict[str, Any]]:
    """同一箱位里仍需留存、送检老师借箱前必须知道的那一件（或几件）。"""
    items: list[dict[str, Any]] = []
    for row in _handovers():
        if _scope_of(row) != scope or _remaining(row) <= 0:
            continue
        items.append({
            "交割单号": row.get("交割单号"),
            "存放格": row.get("存放格"),
            "样品编号": row.get("样品编号"),
            "样品类型": row.get("样品类型"),
            "未返还件数": _remaining(row),
            "原始取样孔": row.get("原始取样孔") or scope[1],
        })
    return items


def _slot_holder_summary(scope: tuple[str, str, str]) -> dict[str, Any]:
    slot = _find_slot(scope)
    holder = _slot_holder(slot) if slot else None
    return {
        "交割范围": dict(zip(SCOPE_FIELDS, scope)),
        "托位状态": slot.get("托位状态") if slot else "无箱位",
        "调阅状态": slot.get("调阅状态") if slot else "无",
        "托位归属交割单号": (
            holder.get("交割单号") if holder else slot.get("占用交割单号") if slot else ""
        ),
        "托位归属样品编号": (
            holder.get("样品编号") if holder else slot.get("占用样品编号") if slot else ""
        ),
        "托位归属经手人": slot.get("占用经办人") if slot else "",
        "需留存清单": _retained_summary(scope),
    }


def _update_linked_sample(row: dict[str, Any], status: str) -> dict[str, Any] | None:
    module = str(row.get("关联模块") or "")
    entry_id = _as_int(row.get("关联记录id"))
    if not module or entry_id <= 0:
        return None
    entry = store.find(module, entry_id)
    if entry is None:
        return None
    entry["status"] = status
    entry["pending"] = status != "检测完成"
    return entry


def _assert_retained(row: dict[str, Any]) -> None:
    if str(row.get("status")) == "已归还" or _remaining(row) == 0:
        raise DomainError(
            "该样品留存件已全部返还，交割已收口",
            {"未返还件数": 0, "原始取样孔": row.get("原始取样孔", "")},
        )


class ContainerHandoverService(BaseModuleService):
    MODULE = HANDOVER
    ENTITY = "容器交割单"
    LIST_FIELDS = _LIST_FIELDS
    REQUIRED_FIELDS = ["交割单号", "项目编号", "钻孔编号", "箱位编号", "样品编号", "样品类型"]
    STATUS_ORDER = ["在库", "已借出", "部分归还", "已归还"]
    ACTION_RULES = {
        "提交复核": "已复核",
        "申请公用托位": "在库",
        "申请占用公用托位": "在库",
        "送检登记": "已借出",
        "借用公用托位": "已借出",
        "发样": "已借出",
        "接单": "已借出",
        "确认清点": "在库",
        "归还": "部分归还",
        "批次重算": "部分归还",
        "释放公用托位": "在库",
    }

    # ---- 查询 -----------------------------------------------------------

    def list_entries(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        rows = list(_handovers())
        for field, expected in (filters or {}).items():
            if field in self.LIST_FIELDS or field in SCOPE_FIELDS:
                rows = [
                    row for row in rows
                    if expected.casefold() in str(row.get(field, "")).casefold()
                ]
        if keyword:
            rows = [
                row for row in rows
                if any(
                    keyword.casefold() in str(row.get(field, "")).casefold()
                    for field in ("交割单号", "样品编号", "原始取样孔", "箱位编号")
                )
            ]
        if status:
            rows = [row for row in rows if row.get("status") == status]
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        return _find_handover(entry_id)

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        scope = {field: values.get(field) for field in SCOPE_FIELDS}
        try:
            _require_scope(scope)
        except DomainError as error:
            return None, [str(error)]
        if missing:
            return None, missing
        rows = _handovers()
        entry = {"id": max((_as_int(row.get("id")) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        if not str(entry.get("交割单号") or "").strip():
            entry["交割单号"] = f"JJ-{entry['id']:04d}"
        entry.update({
            "status": self.STATUS_ORDER[0], "pending": True, "abnormal": False,
            "留存件数": _as_int(values.get("留存件数"), 1),
            "已返还件数": 0, "归还明细": [], "借箱人": "", "接单人": "",
            "发样次数": 0, "复核状态": "未提交", "清点状态": "未发起",
            "托位状态": "未申请", "调阅状态": "无", "送检确认": "",
            "实物交接": "未完成", "原始取样孔": values.get("原始取样孔") or values.get("钻孔编号"),
            "取样深度(m)": values.get("取样深度(m)", ""),
        })
        rows.append(entry)
        return entry, []

    # ---- 动作 -----------------------------------------------------------

    def run_action(
        self,
        entry_id: int,
        action: str,
        *,
        values: dict[str, Any] | None = None,
        remark: str | None = None,
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
        values = values or {}
        operator = str(values.get("经办人") or remark or "保管员").strip() or "保管员"
        with _LOCK:
            row = _find_handover(entry_id)
            if row is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档", None
            handlers = {
                "提交复核": self._submit_review,
                "申请公用托位": self._apply_slot,
                "申请占用公用托位": self._apply_slot,
                "送检登记": self._inspection_register,
                "借用公用托位": self._inspection_register,
                "发样": self._dispatch_sample,
                "接单": self._accept_order,
                "确认清点": self._confirm_inventory,
                "归还": self._return_sample,
                "批次重算": self._recalculate_return,
                "释放公用托位": self._release_slot,
            }
            handler = handlers.get(action)
            if handler is None:
                return None, f"动作「{action}」不属于{self.MODULE}可执行范围", None
            try:
                message, details = handler(row, values, operator)
            except DomainError as error:
                return None, str(error), error.details
            return row, message, details

    def _submit_review(
        self, row: dict[str, Any], values: dict[str, Any], operator: str,
    ) -> tuple[str, dict[str, Any]]:
        if row.get("样品类型") != "岩样":
            raise DomainError(
                "提交复核只适用于岩样交割单",
                {"样品类型": row.get("样品类型"), "原始取样孔": row.get("原始取样孔", "")},
            )
        row["复核状态"] = "已提交"
        linked = _update_linked_sample(row, "已复核")
        details = _release_receipt(row, operator)
        details["复核状态"] = "已提交"
        details["关联记录"] = linked
        message = (
            "岩样复核已提交，释放已完成" if details["释放是否完成"]
            else "岩样复核已提交，但实物未返还，释放未完成"
        )
        return message, details

    def _apply_slot(
        self, row: dict[str, Any], values: dict[str, Any], operator: str,
    ) -> tuple[str, dict[str, Any]]:
        if row.get("样品类型") == "岩样" and row.get("复核状态") != "已提交":
            raise DomainError(
                "岩样需先提交复核，才能申请占用公用托位",
                {"复核状态": row.get("复核状态", "未提交"), "原始取样孔": row.get("原始取样孔", "")},
            )
        _assert_retained(row)
        scope = _resolve_scope(row, values)
        slot = _require_slot(row)
        _assert_slot_consistent(slot)
        if slot.get("调阅状态") == "生效" and slot.get("占用交割单号") != row.get("交割单号"):
            holder = _slot_holder(slot)
            raise DomainError(
                "公用托位已被其他样品占用，需等待归还或释放",
                {
                    **_slot_holder_summary(scope),
                    "本次可用托位": holder.get("样品编号") if holder else slot.get("占用样品编号"),
                    "下一步": "保管员同一时间只能安排一方使用托位；可凭原样品办理下一次发样",
                },
            )
        if slot.get("托位状态") not in ("可分配", "已占用"):
            raise DomainError("托位当前不可申请", _slot_holder_summary(scope))
        _occupy_slot(slot, row, operator)
        row["托位状态"] = "已占用"
        row["调阅状态"] = "生效"
        row["借箱人"] = operator
        row["清点状态"] = "待回复"
        details = {
            **_slot_holder_summary(scope),
            "托位归属": "本单",
            "清点状态": "待回复",
            "原始取样孔": row.get("原始取样孔", ""),
            "下一步": "等待清点回复；清点未回复前托位不释放",
        }
        return "已申请占用公用托位，清点待回复", details

    def _inspection_register(
        self, row: dict[str, Any], values: dict[str, Any], operator: str,
    ) -> tuple[str, dict[str, Any]]:
        if row.get("样品类型") != "土样":
            raise DomainError(
                "送检登记只适用于土样交割单",
                {"样品类型": row.get("样品类型"), "原始取样孔": row.get("原始取样孔", "")},
            )
        _assert_retained(row)
        scope = _require_scope(row)
        slot = _require_slot(row)
        _assert_slot_consistent(slot)
        holder = _slot_holder(slot)
        if (
            slot.get("调阅状态") == "生效"
            and slot.get("占用交割单号") != row.get("交割单号")
        ):
            row["送检确认"] = "未获托位"
            linked = _update_linked_sample(row, "已取样")
            raise DomainError(
                "公用托位已被岩样占用，本次送检登记不能借用托位",
                {
                    **_slot_holder_summary(scope),
                    "本次可用托位": holder.get("样品编号") if holder else slot.get("占用样品编号"),
                    "本次借用结果": "未获托位",
                    "送检确认": "未获托位",
                    "托位归属": holder.get("样品编号") if holder else slot.get("占用样品编号"),
                    "保管员安排": "同一箱位只能安排一方使用托位",
                    "另一经办人可继续办理": "尚未接单的送检员仍可凭原样品办理下一次发样",
                    "原始取样孔": row.get("原始取样孔", ""),
                    "关联记录": linked,
                },
            )
        if slot.get("托位状态") == "已占用" and slot.get("占用交割单号") != row.get("交割单号"):
            raise DomainError("托位已被占用，本次不能借用", _slot_holder_summary(scope))
        _occupy_slot(slot, row, operator)
        row["托位状态"] = "已占用"
        row["调阅状态"] = "生效"
        row["借箱人"] = operator
        row["送检确认"] = "已确认"
        linked = _update_linked_sample(row, "已送检")
        details = {
            **_slot_holder_summary(scope),
            "本次借用结果": "已借用公用托位",
            "送检确认": "已确认",
            "托位归属": "本单",
            "原始取样孔": row.get("原始取样孔", ""),
            "关联记录": linked,
            "下一步": "送检完成后按归还流水结算箱位",
        }
        return "土样送检登记已完成，已借用公用托位", details

    def _dispatch_sample(
        self, row: dict[str, Any], values: dict[str, Any], operator: str,
    ) -> tuple[str, dict[str, Any]]:
        if str(row.get("接单人") or "").strip():
            raise DomainError(
                "该交割单已被接单，不能再用原样品办理下一次发样",
                {
                    "接单人": row.get("接单人"),
                    "原始取样孔": row.get("原始取样孔", ""),
                    "下一步": "由接单人按借箱/调阅流程办理",
                },
            )
        _assert_retained(row)
        row["发样次数"] = _as_int(row.get("发样次数")) + 1
        row["借箱人"] = operator
        row["status"] = "已借出"
        row["pending"] = True
        details = {
            "发样次数": row["发样次数"],
            "接单人": "",
            "交割范围": dict(zip(SCOPE_FIELDS, _scope_of(row))),
            "原始取样孔": row.get("原始取样孔", ""),
            "取样深度(m)": row.get("取样深度(m)", ""),
            "遗留实物": _remaining(row),
            "下一步": "送检员接单后完成实物交接",
        }
        return f"已凭原样品办理第{row['发样次数']}次发样", details

    def _accept_order(
        self, row: dict[str, Any], values: dict[str, Any], operator: str,
    ) -> tuple[str, dict[str, Any]]:
        if str(row.get("接单人") or "").strip():
            raise DomainError("该交割单已被接单", {"接单人": row.get("接单人")})
        row["接单人"] = operator
        row["实物交接"] = "已完成"
        details = {
            "接单人": operator,
            "实物交接": "已完成",
            "交割范围": dict(zip(SCOPE_FIELDS, _scope_of(row))),
            "原始取样孔": row.get("原始取样孔", ""),
            "遗留实物": _remaining(row),
        }
        return "已接单并完成实物交接", details

    def _confirm_inventory(
        self, row: dict[str, Any], values: dict[str, Any], operator: str,
    ) -> tuple[str, dict[str, Any]]:
        result = str(values.get("结果") or "通过").strip()
        row["清点状态"] = f"已回复-{result}"
        details = {
            "清点状态": row["清点状态"],
            "托位归属": row.get("样品编号", ""),
            "原始取样孔": row.get("原始取样孔", ""),
            "下一步": (
                "实物返还后按归还流水结算箱位"
                if result == "通过" else "清点退回，保留托位待复核"
            ),
        }
        return f"清点已回复：{result}", details

    def _return_sample(
        self, row: dict[str, Any], values: dict[str, Any], operator: str,
    ) -> tuple[str, dict[str, Any]]:
        flow_no = str(values.get("归还流水号") or values.get("流水号") or "").strip()
        if not flow_no:
            raise DomainError(
                "归还必须提供归还流水号，用于并发幂等结算",
                {"原始取样孔": row.get("原始取样孔", "")},
            )
        history: list[dict[str, Any]] = row.setdefault("归还明细", [])
        existing = next(
            (item for item in history if item.get("归还流水号") == flow_no), None)
        if existing is not None:
            # 同一笔归还被重放：不重复累加，也不再结算箱位。
            return "该归还流水已结算（幂等重放，未重复结算箱位）", {
                "幂等": True,
                "归还流水号": flow_no,
                "已返还件数": _as_int(row.get("已返还件数")),
                "留存件数": _as_int(row.get("留存件数")),
                "未返还件数": _remaining(row),
                "箱位结算": "未重复结算",
                "原始取样孔": row.get("原始取样孔", ""),
            }

        remaining = _remaining(row)
        if remaining == 0:
            raise DomainError(
                "该交割单留存件已全部返还，无可归还件数",
                {"未返还件数": 0, "原始取样孔": row.get("原始取样孔", "")},
            )
        pieces = _as_int(values.get("件数"), remaining if "件数" not in values else 0)
        if pieces <= 0:
            raise DomainError("归还件数必须大于0", {"未返还件数": remaining})
        if pieces > remaining:
            raise DomainError(
                f"归还件数不能超过未返还件数（未返还{remaining}件）",
                {"未返还件数": remaining, "归还件数": pieces},
            )

        history.append({
            "归还流水号": flow_no,
            "件数": pieces,
            "经办人": operator,
            "时间": _now(),
        })
        row["已返还件数"] = _as_int(row.get("已返还件数")) + pieces
        fully = _remaining(row) == 0
        row["status"] = "已归还" if fully else "部分归还"
        row["pending"] = not fully
        if fully:
            row["实物交接"] = "已完成"
            row["托位状态"] = "已释放"

        settlement = "无需结算"
        slot = _find_slot(_scope_of(row))
        if slot is not None and not _slot_consistent(slot):
            # 实物归还必须如实入账，但状态冲突的箱位不结算，留给保管员核对。
            row["abnormal"] = True
            settlement = "箱位状态冲突，未结算"
        elif slot is not None:
            if fully and slot.get("占用交割单号") == row.get("交割单号"):
                settled: list[str] = slot.setdefault("已结算归还流水", [])
                if flow_no in settled:
                    settlement = "未重复结算"
                else:
                    settled.append(flow_no)
                    _free_slot(slot)
                    settlement = "已结算"
            elif fully:
                settlement = "非当前占用人，未结算箱位"
            else:
                settlement = "部分归还，箱位继续保留"

        details = {
            "幂等": False,
            "归还流水号": flow_no,
            "本次归还件数": pieces,
            "已返还件数": _as_int(row.get("已返还件数")),
            "留存件数": _as_int(row.get("留存件数")),
            "未返还件数": _remaining(row),
            "箱位结算": settlement,
            "交割范围": dict(zip(SCOPE_FIELDS, _scope_of(row))),
            "原始取样孔": row.get("原始取样孔", ""),
            "下一步": (
                "实物已收口，可查未返还清单确认"
                if fully else "仍缺件，禁止按批次重算成全箱归还"
            ),
        }
        message = (
            f"归还{pieces}件已登记，箱位{settlement}" if fully
            else f"归还{pieces}件已登记，仍缺{_remaining(row)}件，按部分归还处理"
        )
        return message, details

    def _recalculate_return(
        self, row: dict[str, Any], values: dict[str, Any], operator: str,
    ) -> tuple[str, dict[str, Any]]:
        """按归还明细重算，只承认实际到账件数，绝不补成全箱归还。"""
        history: list[dict[str, Any]] = row.get("归还明细", []) or []
        total = sum(_as_int(item.get("件数")) for item in history)
        retained = _as_int(row.get("留存件数"))
        if total > retained:
            raise DomainError(
                "归还明细累计超过留存件数，需人工核对",
                {"明细合计": total, "留存件数": retained},
            )
        row["已返还件数"] = total
        fully = total >= retained
        row["status"] = "已归还" if fully else "部分归还"
        row["pending"] = not fully
        if fully:
            row["实物交接"] = "已完成"
            row["托位状态"] = "已释放"
        settlement = "未结算"
        slot = _find_slot(_scope_of(row))
        if fully and slot is not None and slot.get("占用交割单号") == row.get("交割单号"):
            key = f"批次重算:{row.get('id')}"
            settled: list[str] = slot.setdefault("已结算归还流水", [])
            if key not in settled:
                settled.append(key)
                _free_slot(slot)
                settlement = "已结算"
        elif not fully:
            settlement = "部分归还，不得重算成全箱归还"
        details = {
            "重算后已返还件数": total,
            "留存件数": retained,
            "未返还件数": max(retained - total, 0),
            "明细笔数": len(history),
            "箱位结算": settlement,
            "原始取样孔": row.get("原始取样孔", ""),
        }
        return f"已按归还明细重算：返还{total}件，未返还{details['未返还件数']}件", details

    def _release_slot(
        self, row: dict[str, Any], values: dict[str, Any], operator: str,
    ) -> tuple[str, dict[str, Any]]:
        """仅实物全部返还后才允许释放；未返还时保留托位并可追溯原始取样孔。"""
        scope = _resolve_scope(row, values)
        slot = _require_slot(row)
        _assert_slot_consistent(slot)
        if _remaining(row) > 0:
            raise DomainError(
                "实物未全部返还，不能释放公用托位",
                {
                    "未返还件数": _remaining(row),
                    "原始取样孔": row.get("原始取样孔", ""),
                    "交割范围": dict(zip(SCOPE_FIELDS, scope)),
                },
            )
        if slot.get("占用交割单号") != row.get("交割单号"):
            raise DomainError(
                "该交割单不是当前托位占用人，不能释放",
                _slot_holder_summary(scope),
            )
        _free_slot(slot)
        row["托位状态"] = "已释放"
        return "公用托位已释放", {
            **_slot_holder_summary(scope),
            "释放是否完成": True,
            "原始取样孔": row.get("原始取样孔", ""),
        }


class ContainerSlotService(BaseModuleService):
    MODULE = SLOT
    ENTITY = "箱位托位"
    LIST_FIELDS = [
        "项目编号", "钻孔编号", "箱位编号", "托位状态",
        "占用样品编号", "占用交割单号", "占用经办人",
        "调阅状态", "调阅交割单号", "调阅经办人", "备注说明",
    ]
    STATUS_ORDER = ["可分配", "已占用"]
    ACTION_RULES: dict[str, str] = {}

    def list_entries(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        rows = list(_slots())
        for field, expected in (filters or {}).items():
            if field in self.LIST_FIELDS or field in SCOPE_FIELDS:
                rows = [
                    row for row in rows
                    if expected.casefold() in str(row.get(field, "")).casefold()
                ]
        if status:
            rows = [row for row in rows if row.get("托位状态") == status]
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        return store.find_ledger(SLOT, entry_id)

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """箱位台账按项目+钻孔+箱位唯一建账，避免同名箱串用。"""
        try:
            scope = _require_scope(values)
        except DomainError as error:
            return None, [str(error)]
        if _find_slot(scope) is not None:
            return None, ["该交割范围内的箱位已存在，不能重复建账"]
        rows = _slots()
        entry = {
            "id": max((_as_int(row.get("id")) for row in rows), default=0) + 1,
            "项目编号": scope[0], "钻孔编号": scope[1], "箱位编号": scope[2],
            "托位状态": "可分配", "占用样品编号": "", "占用交割单号": "",
            "占用经办人": "", "调阅状态": "无", "调阅交割单号": "",
            "调阅经办人": "", "已结算归还流水": [],
            "备注说明": values.get("备注说明", ""),
        }
        rows.append(entry)
        return entry, []

    def run_action(
        self,
        entry_id: int,
        action: str,
        *,
        values: dict[str, Any] | None = None,
        remark: str | None = None,
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
        """箱位只能通过交割账动作占用/释放，不单独接受状态变更。"""
        if store.find_ledger(SLOT, entry_id) is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档", None
        return (
            None,
            "箱位托位需通过容器交割账的「借用/释放公用托位」动作变更，不能直接改状态",
            {"下一步": "在容器交割账上办理借箱、清点或归还"},
        )


def unreturned_items(
    project_id: str = "", borehole_id: str = "", box_id: str = "",
) -> dict[str, Any]:
    """未返还实物清单：无论托位如何收口，都能追溯原始取样孔。"""
    items: list[dict[str, Any]] = []
    for row in _handovers():
        if _remaining(row) <= 0:
            continue
        scope = _scope_of(row)
        if project_id and scope[0] != project_id:
            continue
        if borehole_id and scope[1] != borehole_id:
            continue
        if box_id and scope[2] != box_id:
            continue
        items.append({
            "交割单号": row.get("交割单号"),
            "项目编号": scope[0],
            "钻孔编号": scope[1],
            "箱位编号": scope[2],
            "存放格": row.get("存放格"),
            "样品编号": row.get("样品编号"),
            "样品类型": row.get("样品类型"),
            "原始取样孔": row.get("原始取样孔") or scope[1],
            "取样深度(m)": row.get("取样深度(m)"),
            "留存件数": _as_int(row.get("留存件数")),
            "已返还件数": _as_int(row.get("已返还件数")),
            "未返还件数": _remaining(row),
            "status": row.get("status"),
            "托位状态": row.get("托位状态"),
        })
    return {"items": items, "total": len(items)}


def slot_view(
    project_id: str = "", borehole_id: str = "", box_id: str = "",
) -> dict[str, Any]:
    """箱位视图：按项目/钻孔/箱位过滤，只读，不释放任何托位。"""
    items: list[dict[str, Any]] = []
    for slot in _slots():
        scope = _scope_of(slot)
        if project_id and scope[0] != project_id:
            continue
        if borehole_id and scope[1] != borehole_id:
            continue
        if box_id and scope[2] != box_id:
            continue
        item = dict(slot)
        item["箱位状态一致"] = _slot_consistent(slot)
        holder = _slot_holder(slot)
        item["托位归属样品编号"] = (
            holder.get("样品编号") if holder else slot.get("占用样品编号", ""))
        items.append(item)
    return {"items": items, "total": len(items)}


def handover_service() -> ContainerHandoverService:
    return ContainerHandoverService()


def linked_handover(module: str, entry_id: int) -> dict[str, Any] | None:
    """按业务模块记录反查对应的容器交割单，供岩样/土样动作消费。"""
    for row in _handovers():
        if (
            str(row.get("关联模块") or "") == module
            and _as_int(row.get("关联记录id")) == entry_id
        ):
            return row
    return None


slot_service = ContainerSlotService()
