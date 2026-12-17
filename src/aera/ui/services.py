"""Service layer for the desktop shell: company create/open/switch and demo loading.

Widgets call these functions only. Posting and reading go through CompanyService and CompanyStore.
"""
import os
from dataclasses import dataclass
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from aera.company import CompanyService
from aera.models import PostingCommand, SplitInput
from aera.storage import CompanyStore

DEMO_NAME = "DEMO Synthetic Company"


class EngineUnavailable(RuntimeError):
    """Raised when a real company needs the native engine and none is configured."""


@dataclass(frozen=True)
class Workspace:
    path: Path
    name: str
    demo: bool
    service: object = None  # CompanyService or None when no engine is configured

    def summary(self):
        snapshot = CompanyStore(self.path).read()
        return {"name": snapshot.metadata.get("name", ""), "path": str(self.path),
                "generation": snapshot.generation, "demo": self.demo,
                "currency": snapshot.metadata.get("currency", "")}


def engine_from_environment(stage_root):
    """The native engine is used only when explicitly configured through AERA_GNUCASH_PYTHON."""
    python = os.environ.get("AERA_GNUCASH_PYTHON", "")
    if not python:
        return None
    from aera.engine import GnuCashEngine
    return GnuCashEngine(Path(python), Path(stage_root))


def create_company(path, name, engine):
    if engine is None:
        raise EngineUnavailable("No native GnuCash engine is configured. Set AERA_GNUCASH_PYTHON.")
    path = Path(path)
    service = CompanyService(engine)
    service.create(path, name=name)
    return open_company(path, engine)


def open_company(path, engine=None):
    path = Path(path)
    snapshot = CompanyStore(path).read()
    name = snapshot.metadata.get("name", path.stem)
    service = CompanyService(engine) if engine is not None else None
    return Workspace(path=path, name=name, demo=False, service=service)


def load_demo(folder):
    """Create or reopen the synthetic demo company in a separate folder. Demo data never enters a real file."""
    from aera.ui.demo import DemoEngine, DEMO_POSTINGS
    folder = Path(folder) / "demo"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "DEMO-Synthetic.aera"
    engine = DemoEngine()
    service = CompanyService(engine)
    if not path.exists():
        service.create(path, name=DEMO_NAME)
        company_id = CompanyStore(path).read().metadata["company_id"]
        for index, (day, amount, memo) in enumerate(DEMO_POSTINGS, start=1):
            command = PostingCommand(str(uuid5(NAMESPACE_URL, f"aera-demo-{index}")), company_id, day, "USD",
                                     memo, (SplitInput(DemoEngine.BANK, amount),
                                            SplitInput(DemoEngine.INCOME, "-" + amount)))
            service.post(path, command, expected_generation=CompanyStore(path).read().generation,
                         actor="demo-loader", approved=True)
    return Workspace(path=path, name=DEMO_NAME, demo=True, service=service)
