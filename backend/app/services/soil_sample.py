"""土样采集领域服务"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.container_handover import handover_service, linked_handover


class SoilSampleService(BaseModuleService):
    MODULE = "soil_sample"
    ENTITY = "土样档案"
    LIST_FIELDS = ["样品编号", "取样钻孔", "取样深度(m)", "样品类型", "取样方法", "取样人", "取样日期", "备注说明"]
    REQUIRED_FIELDS = ["样品编号", "取样钻孔", "取样深度(m)"]
    STATUS_ORDER = ["待取样", "已取样", "已送检", "检测完成"]
    ACTION_RULES = {
        "登记样品": "已取样",
        "送检登记": "已送检",
        "确认结果": "检测完成",
        # 交割账存在时，借用公用托位的动作转由交割账消费
        "借用公用托位": "已送检",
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
        if ledger is None and action == "借用公用托位":
            return None, (
                "该土样未登记容器交割账，无法借用公用托位；"
                "请先在容器交割账登记留存箱位"
            ), {"原始取样孔": (self.get_entry(entry_id) or {}).get("取样钻孔", "")}
        if ledger is not None and action in ("送检登记", "借用公用托位"):
            entry, message, details = handover_service().run_action(
                int(ledger["id"]), action, values=values, remark=remark)
            sample = self.get_entry(entry_id)
            if entry is None:
                # 托位未借到时土样保持原状态，交割账回执说明原因；不倒退已送检记录
                return None, message, details
            if sample is not None:
                sample["status"] = "已送检"
                sample["pending"] = True
            return sample, message, details
        return super().run_action(entry_id, action, values=values, remark=remark)
