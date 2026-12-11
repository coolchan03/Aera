# DRAFT (M22.04): consent-gated bank sync that resumes from the last committed page.
# Rows are keyed by provider id, so a page re-fetched after an interruption adds nothing new.

from __future__ import annotations


class ConsentMissing(Exception):
    pass


class ResumableSync:
    def __init__(self, consent_granted: bool):
        if not consent_granted:
            raise ConsentMissing("bank sync requires recorded consent")
        self.cursor = 0
        self.rows: dict[str, dict] = {}

    def commit_page(self, page_index: int, transactions: list[dict]) -> None:
        if page_index != self.cursor:
            return  # out-of-order or repeated page: already committed or not yet due
        for tx in transactions:
            self.rows.setdefault(tx["provider_id"], tx)
        self.cursor += 1


def run_sync(sync: ResumableSync, pages: list[list[dict]], fail_after: int | None = None) -> None:
    for i in range(sync.cursor, len(pages)):
        if fail_after is not None and i == fail_after:
            raise ConnectionError("simulated network interruption")
        sync.commit_page(i, pages[i])
