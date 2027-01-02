"""Run the desktop shell: python -m aera.ui

Also the frozen exe entry point. `run-backups --list <file>` runs the background backup job without a window.
`--native-selfcheck <result.json> [work_folder]` runs the
packaged self-check without loading Qt, so a headless Windows runner can verify that the
exe creates, posts to, saves and reopens a real synthetic company with its bundled engine.
"""
import sys


def main(arguments=None):
    arguments = list(sys.argv[1:] if arguments is None else arguments)
    if arguments and arguments[0] == "--native-selfcheck":
        from aera.ui.selfcheck import main as selfcheck_main
        return selfcheck_main(arguments[1:])
    if arguments and arguments[0] == "run-backups":  # the background backup job (aera.backup_task), no window
        import json
        from aera.backup_task import TaskError, run_listed
        if len(arguments) != 3 or arguments[1] != "--list":
            print("usage: Aera run-backups --list backup-task.json", file=sys.stderr)
            return 2
        from pathlib import Path
        # The windowed Aera.exe has no console, so the outcome is also written beside the list for the Backups page.
        log = Path(arguments[2]).with_name("backup-task-last.json")
        try:
            text = json.dumps(run_listed(arguments[2]), indent=2)
            code = 0
        except TaskError as error:
            text, code = json.dumps({"error": str(error)}), 1
        try:
            log.write_text(text, encoding="utf-8")
        except OSError:
            pass
        if sys.stdout is not None:
            print(text)
        return code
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
