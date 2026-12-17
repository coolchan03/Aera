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
