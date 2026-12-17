"""Run the desktop shell: python -m aera.ui"""
import sys

from PySide6.QtWidgets import QApplication

from aera.ui.services import engine_from_environment
from aera.ui.settings import config_dir
from aera.ui.shell import MainWindow


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    folder = config_dir()
    window = MainWindow(folder, engine=engine_from_environment(folder / "stage"))
    window.resize(1100, 700)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
