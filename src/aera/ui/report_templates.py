"""Saved report templates (report, column choice and calculated rows) in the company file. No Qt here."""
from dataclasses import dataclass

from aera.company_records import load_state, update_group
from aera.definitions import DefinitionStore, ReportDefinition


@dataclass(frozen=True)
class Template:
    name: str
    kind: str
    columns: str
    formulas: tuple  # (label, expression): calculated rows
    version: int
    column_formulas: tuple = ()  # (label, expression): calculated columns


def saved(store):
    """The latest version of each saved template, by name."""
    book = load_state(store).get("templates") or DefinitionStore()
    latest = [book.latest(identity) for identity in book.all_ids()]
    pick = lambda d, column: tuple((f["label"], f["expression"]) for f in d.formulas
                                   if (f.get("axis") == "column") == column)
    return [Template(d.name, d.kind, d.group_by or "total", pick(d, False), d.version, pick(d, True))
            for d in sorted(latest, key=lambda d: d.name.lower())]


def save(store, name, kind, columns, formulas, column_formulas=()):
    """Save under name; an existing name gets a new version. Refuses malformed formulas."""
    import ast
    name = name.strip()
    used = set()
    for label, expression in (*formulas, *column_formulas):
        try:
            tree = ast.parse(expression, mode="eval")
        except SyntaxError:
            raise ValueError(f"formula {label!r} is not well formed") from None
        calls = {n.func for n in ast.walk(tree) if isinstance(n, ast.Call)}
        used |= {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and n not in calls}
    definition = ReportDefinition(name, kind, (), columns,
                                  tuple({"label": a, "expression": b} for a, b in formulas)
                                  + tuple({"label": a, "expression": b, "axis": "column"} for a, b in column_formulas),
                                  tuple(sorted(used)))

    def mutate(book):
        same = next((i for i in book.all_ids() if book.latest(i).name == name), None)
        return book.save(definition, same)

    return update_group(store, "templates", DefinitionStore, mutate)
