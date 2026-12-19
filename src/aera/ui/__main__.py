"""Run the desktop shell: python -m aera.ui"""
import sys

from PySide6.QtWidgets import QApplication

from aera.bundled_runtime import BundledRuntimeError
from aera.ui.services import engine_from_environment
from aera.ui.settings import config_dir
from aera.ui.shell import MainWindow


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    folder = config_dir()
    warning = None
    try:
        engine = engine_from_environment(folder / "stage")
    except BundledRuntimeError as error:
        engine = None
        warning = str(error)
    window = MainWindow(folder, engine=engine)
    window.resize(1100, 700)
    window.show()
    if warning:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.warning(window, "Bundled GnuCash runtime",
                            f"{warning}\n\nThe app started without the native ledger engine.")
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
