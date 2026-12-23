"""Run the desktop shell: python -m aera.ui

Also the frozen exe entry point. `--native-selfcheck <result.json> [work_folder]` runs the
packaged self-check without loading Qt, so a headless Windows runner can verify that the
exe creates, posts to, saves and reopens a real synthetic company with its bundled engine.
"""
import sys


def main(arguments=None):
    arguments = list(sys.argv[1:] if arguments is None else arguments)
    if arguments and arguments[0] == "--native-selfcheck":
        from aera.ui.selfcheck import main as selfcheck_main
        return selfcheck_main(arguments[1:])
    from PySide6.QtWidgets import QApplication
    from aera.ui.services import engine_from_environment
    from aera.ui.settings import config_dir
    from aera.ui.shell import MainWindow
    app = QApplication.instance() or QApplication(sys.argv)
    folder = config_dir()
    window = MainWindow(folder, engine=engine_from_environment(folder / "stage"))
    window.resize(1280, 800)
    window.show()
    window.open_test_company_on_first_run()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
