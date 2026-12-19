"""Resolve the constant parts of KIWI tooltip calculations during data sync.

Keep unknown expressions dynamic. Client formulas are data only, never code.
"""

from __future__ import annotations

import re


def field_id(name: str) -> str:
    """CDragon can publish a lower-case FNV-1a key instead of a readable field."""
    value = 2166136261
    for byte in name.lower().encode("utf-8"):
        value = ((value ^ byte) * 16777619) & 0xFFFFFFFF
    return f"{{{value:08x}}}"


class TooltipValues:
    def __init__(self, spell: dict):
        self.constants = {
            row["name"].lower(): row["values"][0]
            for row in spell.get("DataValues", [])
            if row.get("name") and row.get("values") and len(set(row["values"])) == 1
        }
        self.formulas = {k.lower(): v for k, v in spell.get("mSpellCalculations", {}).items()}

    def constant(self, part: dict):
        if part.get("__type") == "NumberCalculationPart":
            return part.get("mNumber")
        if part.get("__type") == "NamedDataValueCalculationPart":
            return self.constants.get(part.get("mDataValue", "").lower())
        return None

    def resolve(self, match: re.Match) -> str:
        key, _, factor = match[1].lower().partition("*")
        if factor and not re.fullmatch(r"-?\d+(?:\.\d+)?", factor):
            return "（动态）"
        scale = float(factor or 1)
        unit = match[2]
        if key in self.constants:
            return f"{self.constants[key] * scale:.5g}{unit}"
        formula = self.formulas.get(key) or self.formulas.get(field_id(key), {})
        parts = formula.get("mFormulaParts", [])
        if not parts or "ResultModifier" in formula:
            return "（动态）"
        if "mMultiplier" in formula:
            mult = self.constant(formula["mMultiplier"])
            if mult is None:
                return "（动态）"
            scale *= mult
        if formula.get("mDisplayAsPercent"):
            scale *= 100
            unit = "%"

        base = end = 0.0
        has_base = has_stat = False
        for part in parts:
            kind = part["__type"]
            if kind in {"StatByNamedDataValueCalculationPart", "StatByCoefficientCalculationPart"}:
                has_stat = True
            elif kind == "ByCharLevelInterpolationCalculationPart":
                if "mStartValue" not in part or "mEndValue" not in part:
                    return "（动态）"
                base += part["mStartValue"]
                end += part["mEndValue"]
                has_base = True
            elif (number := self.constant(part)) is not None:
                base += number
                end += number
                has_base = True
            else:
                return "（动态）"
        if not has_base:
            return "（动态）"
        start = base * scale
        if "mRangedMultiplier" in formula:
            ratio = self.constant(formula["mRangedMultiplier"])
            if ratio is None or end != base or has_stat:
                return "（动态）"
            return f"（近战{start:.5g}{unit}，远程约{start * ratio:.3g}{unit}）"
        amount = f"{start:.5g}{unit}"
        notes = []
        if base != end:
            amount += f"–{end * scale:.5g}{unit}"
            notes.append("随等级")
        if has_stat:
            notes.append("另计属性加成")
        return amount + ("（" + "，".join(notes) + "）" if notes else "")

    def expand(self, text: str) -> str:
        return re.sub(r"@([^@]+)@([%％]?)", self.resolve, text)
