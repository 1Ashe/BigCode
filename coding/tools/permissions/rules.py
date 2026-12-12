from __future__ import annotations

import fnmatch
import re
from typing import Literal

from ..base import PermissionDecision
from .models import PermissionRule, PermissionTarget



class RuleEngine:

    def __init__(
        self,
        allow_rules: list[PermissionRule] | None = None,
        deny_rules: list[PermissionRule] | None = None,
        ask_rules: list[PermissionRule] | None = None,
    ) -> None:
        self.allow_rules: list[PermissionRule] = list(allow_rules or [])
        self.deny_rules: list[PermissionRule] = list(deny_rules or [])
        self.ask_rules: list[PermissionRule] = list(ask_rules or [])


    def match_tool(self, target: PermissionTarget, behavior: str) -> PermissionRule | None:
        rules: list[PermissionRule] = getattr(self, f"{behavior}_rules")
        for rule in rules:
            if rule.pattern is not None:
                continue
            if rule.tool_name in {"*", target.tool_name}:
                return rule
        return None


    def match_content(self, target: PermissionTarget, behavior: str) -> PermissionRule | None:
        rules: list[PermissionRule] = getattr(self, f"{behavior}_rules")
        haystack = _target_haystack(target)
        for rule in rules:
            if rule.pattern is None:
                continue
            if rule.tool_name not in {"*", target.tool_name}:
                continue
            if fnmatch.fnmatch(haystack, rule.pattern):
                return rule
        return None


    def add_rule(self, rule: PermissionRule, behavior: str) -> None:
        getattr(self, f"{behavior}_rules").append(rule)

    def remove_rule(self, rule: PermissionRule, behavior: str) -> None:
        rules: list[PermissionRule] = getattr(self, f"{behavior}_rules")
        rules[:] = [r for r in rules if r != rule]



def _target_haystack(target: PermissionTarget) -> str:
    return target.command or str(target.path or "") or target.network_url or ""


def _decision_from_rule(
    rule: PermissionRule,
    behavior: Literal["allow", "deny", "ask"],
    fallback: str,
) -> PermissionDecision:
    return PermissionDecision(
        behavior,
        message=rule.reason or fallback,
        reason=rule.reason,
        rule=rule.source,
        decision_reason={
            "type": "rule",
            "rule": {
                "ruleBehavior": behavior,
                "source": rule.source,
                "toolName": rule.tool_name,
                "pattern": rule.pattern,
            },
        },
    )


def _is_unrelaxable(decision: PermissionDecision) -> bool:
    if decision.behavior == "deny":
        return True
    return decision.behavior == "ask" and decision.reason_type in {
        "rule", "safetyCheck", "requiresUserInteraction",
    }



def parse_permission_rule_string(
    raw: str,
    behavior: Literal["allow", "deny", "ask"],
    *,
    source: str = "config",
) -> PermissionRule:

    text = raw.strip()
    match = re.fullmatch(r"([^()]+)\((.*)\)", text)
    if match:
        return PermissionRule(
            tool_name=match.group(1).strip(),
            behavior=behavior,
            pattern=match.group(2),
            source=source,
        )
    return PermissionRule(tool_name=text, behavior=behavior, source=source)
