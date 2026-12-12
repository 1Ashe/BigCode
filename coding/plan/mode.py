from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from bigcode.coding.tools.permissions import PermissionMode


_VALID_PERMISSION_MODES = {"default", "acceptEdits", "plan", "bypassPermissions", "dontAsk", "auto"}


@dataclass
class PlanModeState:
    active: bool = False
    pre_plan_permission_mode: PermissionMode | None = None
    plan_file: str | None = None
    plan_slug: str | None = None
    approved_plan: str | None = None
    has_exited_plan_mode: bool = False
    needs_exit_attachment: bool = False
    needs_reentry_attachment: bool = False

    def to_snapshot(self) -> dict[str, Any]:
        return {
            "active": self.active,
            "pre_plan_permission_mode": self.pre_plan_permission_mode,
            "plan_file": self.plan_file,
            "plan_slug": self.plan_slug,
            "approved_plan": self.approved_plan,
            "has_exited_plan_mode": self.has_exited_plan_mode,
            "needs_exit_attachment": self.needs_exit_attachment,
            "needs_reentry_attachment": self.needs_reentry_attachment,
        }

    def apply_snapshot(self, data: dict[str, Any] | None) -> None:
        if not isinstance(data, dict):
            return
        self.active = bool(data.get("active", self.active))
        pre_mode = data.get("pre_plan_permission_mode")
        self.pre_plan_permission_mode = (
            pre_mode if isinstance(pre_mode, str) and pre_mode in _VALID_PERMISSION_MODES else self.pre_plan_permission_mode
        )
        if data.get("plan_file"):
            self.plan_file = str(data["plan_file"])
        if data.get("plan_slug"):
            self.plan_slug = str(data["plan_slug"])
        if "approved_plan" in data and data.get("approved_plan") is not None:
            self.approved_plan = str(data["approved_plan"])
        self.has_exited_plan_mode = bool(data.get("has_exited_plan_mode", self.has_exited_plan_mode))
        self.needs_exit_attachment = bool(data.get("needs_exit_attachment", self.needs_exit_attachment))
        self.needs_reentry_attachment = bool(data.get("needs_reentry_attachment", self.needs_reentry_attachment))
