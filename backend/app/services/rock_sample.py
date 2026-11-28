"""岩样鉴定领域服务"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.container_handover import handover_service, linked_handover


class RockSampleService(BaseModuleService):
    MODULE = "rock_sample"
    ENTITY = "岩样档案"
    LIST_FIELDS = ["岩样编号", "取样钻孔", "岩石名称", "风化程度", "RQD指标", "鉴定人", "鉴定日期", "备注说明"]
    REQUIRED_FIELDS = ["岩样编号", "取样钻孔", "岩石名称"]
    STATUS_ORDER = ["待鉴定", "已鉴定", "已复核", "需补充"]
    ACTION_RULES = {
        "确认鉴定": "已鉴定",
        "提交复核": "已复核",
        "补充信息": "需补充",
        # 下列动作在持有交割账时由容器交割账执行
        "申请占用公用托位": "已复核",
        "借用公用托位": "已复核",
    }
    NEGATIVE_ACTIONS = []

    def run_action(
        self,
        entry_id: int,
        action: str,
        *,
        values: dict[str, Any] | None = None,
        remark: str | None = None,
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
        ledger = linked_handover(self.MODULE, entry_id)
        if ledger is None and action in ("申请占用公用托位", "借用公用托位"):
            return None, (
                "该岩样未登记容器交割账，无法借用公用托位；"
                "请先在容器交割账登记留存箱位"
            ), {"原始取样孔": (self.get_entry(entry_id) or {}).get("取样钻孔", "")}
        if ledger is not None and action in ("提交复核", "申请占用公用托位", "借用公用托位"):
            entry, message, details = handover_service().run_action(
                int(ledger["id"]), action, values=values, remark=remark)
            if entry is None:
                return None, message, details
            # 同步岩样档案状态，回执里仍带交割账明细
            sample = self.get_entry(entry_id)
            if sample is not None and action == "提交复核":
                sample["status"] = "已复核"
                sample["pending"] = False
            return sample, message, details
        return super().run_action(entry_id, action, values=values, remark=remark)
