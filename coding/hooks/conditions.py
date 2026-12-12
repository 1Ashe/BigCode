from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .models import HookContext


@dataclass
class Condition:
    field: str
    operator: str
    value: str

    def evaluate(self, ctx: HookContext) -> bool:
        field_value = ctx.get_field(self.field)
        if self.operator == "==":
            return field_value == self.value
        if self.operator == "!=":
            return field_value != self.value
        if self.operator == "=~":
            pattern = self.value
            if pattern.startswith("/") and pattern.endswith("/"):
                pattern = pattern[1:-1]
            try:
                return bool(re.search(pattern, field_value))
            except re.error:
                return False
        if self.operator == "~=":
            return fnmatch.fnmatch(field_value, self.value)
        return False


@dataclass
class ConditionGroup:
    conditions: list[Condition] = field(default_factory=list)
    logic: str = "and"

    def evaluate(self, ctx: HookContext) -> bool:
        if not self.conditions:
            return True
        if self.logic == "and":
            return all(condition.evaluate(ctx) for condition in self.conditions)
        return any(condition.evaluate(ctx) for condition in self.conditions)


class ConditionParseError(Exception):
    pass


_OPERATORS = ("==", "!=", "=~", "~=")


def parse_condition(expr: str) -> ConditionGroup | None:
    if not expr or not expr.strip():
        return None

    expr = expr.strip()
    has_and = "&&" in expr
    has_or = "||" in expr
    if has_and and has_or:
        raise ConditionParseError("Cannot mix '&&' and '||' in one hook condition. Split it into separate hooks.")

    if has_and:
        parts = expr.split("&&")
        logic = "and"
    elif has_or:
        parts = expr.split("||")
        logic = "or"
    else:
        parts = [expr]
        logic = "and"

    return ConditionGroup(conditions=[_parse_single(part) for part in parts], logic=logic)


def _parse_single(expr: str) -> Condition:
    expr = expr.strip()
    for operator in _OPERATORS:
        idx = expr.find(operator)
        if idx == -1:
            continue
        field_part = expr[:idx].strip()
        value_part = expr[idx + len(operator) :].strip()
        if value_part.startswith('"') and value_part.endswith('"'):
            value_part = value_part[1:-1]
        elif value_part.startswith("'") and value_part.endswith("'"):
            value_part = value_part[1:-1]
        if not field_part:
            raise ConditionParseError(f"Missing field in condition: {expr!r}")
        return Condition(field=field_part, operator=operator, value=value_part)
    raise ConditionParseError(f"No valid operator found in condition: {expr!r}")
