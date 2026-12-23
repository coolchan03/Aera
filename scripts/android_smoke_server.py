"""A synthetic company served on port 8000 for the Android emulator check. Never used by the app."""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from aera import security  # noqa: E402
from aera.company import CompanyService  # noqa: E402
from aera.storage import CompanyStore  # noqa: E402
from aera.web import make_server  # noqa: E402
from tests.test_company import WorkflowOnlyEngine  # noqa: E402

folder = pathlib.Path(sys.argv[1]).resolve()
folder.mkdir(parents=True, exist_ok=True)
company = folder / "Smoke.aera"
engine = WorkflowOnlyEngine()
CompanyService(engine).create(company, name="Emulator check")
security.create_user(CompanyStore(company), "tester", "synthetic-pass-1", role="admin")
print("ready", flush=True)
import os  # noqa: E402
os.chdir(folder)
make_server("127.0.0.1", 8000, engine=engine).serve_forever()
