# DRAFT (M22.03): replay of offline drafts. Each client op has an id; a replayed id is a
# no-op. An op built on a stale base version is recorded as a conflict, never applied over.

from __future__ import annotations


class OfflineReplayer:
    def __init__(self, version: int = 0):
        self.version = version
        self.applied_ids: set[str] = set()
        self.conflicts: list[dict] = []
        self.data: dict = {}

    def replay(self, op: dict) -> str:
        op_id = op["op_id"]
        if op_id in self.applied_ids:
            return "duplicate"
        if op["base_version"] != self.version:
            self.conflicts.append({"op_id": op_id, "base_version": op["base_version"],
                                   "current_version": self.version})
            return "conflict"
        self.data[op["key"]] = op["value"]
        self.applied_ids.add(op_id)
        self.version += 1
        return "applied"
