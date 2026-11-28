"""领域异常：路由层只负责把业务规则给出的说明翻译成接口回执。"""
from __future__ import annotations

from typing import Any


class DomainError(ValueError):
    """可直接展示给经办人的业务规则错误，附带结构化回执。"""

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.details = details or {}
