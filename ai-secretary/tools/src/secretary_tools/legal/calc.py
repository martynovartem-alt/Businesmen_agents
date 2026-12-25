"""The calculator of legal support. Models pass the figures, this code returns the result.

A model does not add, multiply or count days in an answer the owner will act on. It calls
`calc` with the numbers it took from a source or from the owner, and writes down what came back.
Money is counted in decimal, so 0.1 % of 157 340 ₽ is exact.
"""
from __future__ import annotations

import ast
import calendar
import re
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

OPS = ("sum", "diff", "product", "ratio", "percent_of", "penalty", "days_between", "add_days", "add_months")


class CalcError(Exception):
    pass


def _num(value) -> Decimal:
    try:
        return Decimal(str(value).replace(" ", "").replace(" ", "").replace(",", "."))
    except (InvalidOperation, ValueError):
        raise CalcError(f"«{value}» is not a number") from None


def _day(value) -> date:
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError:
        raise CalcError(f"«{value}» is not a date; write it as YYYY-MM-DD") from None


def fmt(value: Decimal) -> str:
    """12345.5 -> «12 345,50»; whole numbers stay whole."""
    q = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if q == q.to_integral_value():
        return f"{int(q):,}".replace(",", " ")
    whole, frac = f"{q:,.2f}".split(".")
    return whole.replace(",", " ") + "," + frac


def evaluate(expr: str) -> Decimal:
    """A plain arithmetic line as the owner would say it: «15 × 12 × 2 000 × 70% × 40%», «(69 500 + 64 500) / 50».

    Only numbers, + − × / and brackets. A percent sign means a hundredth: 40% is 0.4.
    """
    s = (expr or "").strip()
    if not s or len(s) > 300:
        raise CalcError("the expression is empty or too long")
    s = s.replace("−", "-").replace("–", "-").replace("—", "-").replace("÷", "/").replace(":", "/").replace("×", "*")
    s = re.sub(r"(?<=[\d)%])\s*[xхXХ]\s*(?=[\d(])", "*", s)          # «12 х 2000», Latin or Cyrillic
    s = re.sub(r"(?<=\d)[ \u00a0\u202f](?=\d{3}(?!\d))", "", s)       # «2 000» -> 2000
    s = re.sub(r"(?<=\d),(?=\d)", ".", s)
    s = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"(\1/100)", s)
    if not re.fullmatch(r"[\d.+\-*/() ]+", s):
        raise CalcError(f"«{expr}» has something other than numbers, + − × / and brackets")
    try:
        tree = ast.parse(s, mode="eval")
    except SyntaxError:
        raise CalcError(f"«{expr}» cannot be read as arithmetic") from None

    def walk(node) -> Decimal:
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return Decimal(str(node.value))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            return -walk(node.operand) if isinstance(node.op, ast.USub) else walk(node.operand)
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
            x, y = walk(node.left), walk(node.right)
            if isinstance(node.op, ast.Add):
                return x + y
            if isinstance(node.op, ast.Sub):
                return x - y
            if isinstance(node.op, ast.Mult):
                return x * y
            if y == 0:
                raise CalcError("division by zero")
            return x / y
        raise CalcError(f"«{expr}» cannot be read as arithmetic")
    return walk(tree)


def calc(op: str, a=None, b=None, values=None, start=None, end=None, days=None, months=None) -> str:
    """One operation; the answer is a line the model copies into its text."""
    if op == "sum":
        nums = [_num(v) for v in (values or [])]
        if len(nums) < 2:
            raise CalcError("sum needs at least two numbers in `values`")
        return " + ".join(fmt(n) for n in nums) + " = " + fmt(sum(nums, Decimal(0)))
    if op in ("diff", "product", "ratio", "percent_of"):
        x, y = _num(a), _num(b)
        if op == "diff":
            return f"{fmt(x)} − {fmt(y)} = {fmt(x - y)}"
        if op == "product":
            return f"{fmt(x)} × {fmt(y)} = {fmt(x * y)}"
        if op == "ratio":
            if y == 0:
                raise CalcError("division by zero")
            return f"{fmt(x)} / {fmt(y)} = {fmt(x / y)}"
        return f"{fmt(y)} % от {fmt(x)} = {fmt(x * y / 100)}"
    if op == "penalty":
        base, rate, n = _num(a), _num(b), _num(days)
        if n < 0 or n != n.to_integral_value():
            raise CalcError("`days` must be a whole number, zero or more")
        return f"{fmt(base)} × {fmt(rate)} % × {int(n)} дн. = {fmt(base * rate / 100 * n)}"
    if op == "days_between":
        d1, d2 = _day(start), _day(end)
        return f"с {d1:%d.%m.%Y} по {d2:%d.%m.%Y}: {(d2 - d1).days} дн. (первый день не считается)"
    if op == "add_days":
        d1, n = _day(start), int(_num(days))
        return f"{d1:%d.%m.%Y} + {n} дн. = {d1 + timedelta(days=n):%d.%m.%Y}"
    if op == "add_months":
        d1, n = _day(start), int(_num(months))
        y, m = divmod(d1.year * 12 + d1.month - 1 + n, 12)
        d2 = date(y, m + 1, min(d1.day, calendar.monthrange(y, m + 1)[1]))
        return f"{d1:%d.%m.%Y} + {n} мес. = {d2:%d.%m.%Y}"
    raise CalcError(f"unknown operation «{op}»; use one of: {', '.join(OPS)}")
