"""Safe report formulas: arithmetic over named rows with exact Decimal values.
Only numbers, row names, + - * / and parentheses are allowed; everything else is rejected."""
import ast
import re
from decimal import Decimal, DivisionByZero, InvalidOperation


class FormulaError(ValueError):
    pass


class FormulaDivisionError(FormulaError):
    """Division by zero for the supplied values; the formula itself may still be well formed."""


def _ratio(a, b):
    if b == 0:
        raise FormulaDivisionError("ratio denominator is zero")
    return a / b


def _pct_change(a, b):
    if a == 0:
        raise FormulaDivisionError("pct_change base value is zero")
    return (b - a) / a * Decimal("100")


def _variance(a, b):
    return b - a


# Only these calls are allowed; each takes exactly two row values.
_CALLS = {"ratio": _ratio, "pct_change": _pct_change, "variance": _variance}


def evaluate(formula, rows):
    try:
        tree = ast.parse(formula, mode="eval")
    except SyntaxError as error:
        raise FormulaError(f"syntax error: {error.msg}") from None
    # Re-read numeric literals from source text so 0.1 stays exact, not a binary float.

    def number_text(node):
        segment = ast.get_source_segment(formula, node)
        return segment if segment is not None else repr(node.value)

    def walk(node):
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                raise FormulaError("only numeric literals are allowed")
            return Decimal(number_text(node))
        if isinstance(node, ast.Name):
            if node.id not in rows:
                raise FormulaError(f"unknown row {node.id!r}")
            return rows[node.id]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            value = walk(node.operand)
            return -value if isinstance(node.op, ast.USub) else value
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
            left, right = walk(node.left), walk(node.right)
            try:
                if isinstance(node.op, ast.Add):
                    return left + right
                if isinstance(node.op, ast.Sub):
                    return left - right
                if isinstance(node.op, ast.Mult):
                    return left * right
                return left / right
            except (DivisionByZero, InvalidOperation, ZeroDivisionError):
                raise FormulaDivisionError("division by zero or invalid operation") from None
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id in _CALLS and not node.keywords and len(node.args) == 2):
            return _CALLS[node.func.id](walk(node.args[0]), walk(node.args[1]))
        raise FormulaError(f"unsupported construct: {type(node).__name__}")

    return walk(tree)


_METRICS = ("net_income",)


def _safe_name(text):
    return re.sub(r"\W", "_", text)


def dimension_rows(grouped, metric="net_income"):
    """Name each dimension group total so formulas can reference it, e.g. customer__Acme.

    grouped is the output of reports.profit_and_loss_by_dimension. Names are identifiers built
    from the dimension and value; two values that map to the same name are rejected.
    """
    if metric not in _METRICS:
        raise FormulaError(f"metric {metric!r} is not supported for dimension groups")
    rows = {}
    for value, pnl in grouped.groups.items():
        name = f"{_safe_name(grouped.dimension)}__{_safe_name(value)}"
        if name in rows:
            raise FormulaError(f"dimension values collide on formula name {name!r}")
        rows[name] = getattr(pnl, metric)
    return rows
