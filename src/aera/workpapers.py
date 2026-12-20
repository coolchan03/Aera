"""Append-only review notes attached to workpapers. Resolution is recorded, never deleted."""
from dataclasses import dataclass, field, replace


@dataclass(frozen=True)
class WorkpaperNote:
    note_id: str
    workpaper_id: str
    sequence: int
    author_role: str
    text: str
    resolved: bool = False
    resolved_by_role: str = ""


@dataclass
class WorkpaperLog:
    _notes: list = field(default_factory=list)

    def add_note(self, workpaper_id, author_role, text):
        if not isinstance(workpaper_id, str) or not workpaper_id.strip():
            raise ValueError("Workpaper id must not be blank")
        if not isinstance(author_role, str) or not author_role.strip():
            raise ValueError("Review note author role must not be blank")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Review note text must not be blank")
        sequence = sum(1 for n in self._notes if n.workpaper_id == workpaper_id) + 1
        note = WorkpaperNote(note_id=f"{workpaper_id}#{sequence}",
                             workpaper_id=workpaper_id, sequence=sequence,
                             author_role=author_role, text=text)
        self._notes.append(note)
        return note

    def resolve(self, note_id, resolved_by_role):
        for index, note in enumerate(self._notes):
            if note.note_id == note_id:
                if note.resolved:
                    raise ValueError(f"Note {note_id} is already resolved")
                self._notes[index] = replace(note, resolved=True,
                                             resolved_by_role=resolved_by_role)
                return self._notes[index]
        raise KeyError(note_id)

    def notes(self, workpaper_id):
        return tuple(n for n in self._notes if n.workpaper_id == workpaper_id)

    def to_list(self):
        """Append-only notes as plain dictionaries for the company records."""
        return [{"note_id": n.note_id, "workpaper_id": n.workpaper_id, "sequence": n.sequence,
                 "author_role": n.author_role, "text": n.text, "resolved": n.resolved,
                 "resolved_by_role": n.resolved_by_role} for n in self._notes]

    @classmethod
    def from_list(cls, rows):
        if not isinstance(rows, list):
            raise ValueError("workpaper notes must be a list")
        log = cls()
        seen = set()
        for row in rows:
            fields = {"note_id", "workpaper_id", "sequence", "author_role", "text",
                      "resolved", "resolved_by_role"}
            if not isinstance(row, dict) or set(row) != fields:
                raise ValueError("a saved workpaper note has missing or unknown fields")
            if row["note_id"] in seen:
                raise ValueError("saved workpaper notes contain a duplicate id")
            seen.add(row["note_id"])
            if not isinstance(row["sequence"], int) or row["sequence"] < 1:
                raise ValueError("a saved workpaper note sequence must be a positive integer")
            if not isinstance(row["resolved"], bool):
                raise ValueError("a saved workpaper note resolved flag must be true or false")
            if not all(isinstance(row[k], str) for k in ("note_id", "workpaper_id", "author_role",
                                                         "text", "resolved_by_role")):
                raise ValueError("saved workpaper note text fields must be text")
            log._notes.append(WorkpaperNote(**row))
        return log
