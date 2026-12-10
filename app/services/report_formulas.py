"""Custom formulas over report rows (Section 17), rough draft.

Default choice: a formula is a sum/difference of named row totals, for example
"income - cogs - expenses". Only names, numbers, + - * / and parentheses are
accepted, so no code is ever evaluated. Division by zero yields None.
"""

import ast
import operator
import re

_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
_NAME = re.compile(r"^[a-z][a-z_]{0,39}$")
MAX_LEN = 200


def validate(formula: str) -> str:
    if not isinstance(formula, str) or not formula.strip():
        raise ValueError("formula is required")
    if len(formula) > MAX_LEN:
        raise ValueError(f"formula may be at most {MAX_LEN} characters")
    try:
        tree = ast.parse(formula.strip(), mode="eval")
    except SyntaxError:
        raise ValueError("formula is not valid") from None
    _check(tree.body)
    return formula.strip()


def _check(node):
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        _check(node.left)
        _check(node.right)
    elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        _check(node.operand)
    elif isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return
    elif isinstance(node, ast.Name) and _NAME.match(node.id):
        return
    else:
        raise ValueError("formula may use row names, numbers, + - * / and parentheses only")


def evaluate(formula: str, rows: dict):
    """Value of the formula with rows {name: amount}; None if a name is missing
    or a division has a zero divisor. Result rounded to the cent."""
    tree = ast.parse(validate(formula), mode="eval").body

    def ev(node):
        if isinstance(node, ast.BinOp):
            a, b = ev(node.left), ev(node.right)
            if a is None or b is None:
                return None
            if isinstance(node.op, ast.Div) and b == 0:
                return None
            return _OPS[type(node.op)](a, b)
        if isinstance(node, ast.UnaryOp):
            v = ev(node.operand)
            return None if v is None else -v
        if isinstance(node, ast.Constant):
            return node.value
        if node.id not in rows or rows[node.id] is None:
            return None
        return rows[node.id]

    value = ev(tree)
    return None if value is None else round(float(value), 2)
