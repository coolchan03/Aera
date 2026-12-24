"""The area that holds open screens: as tabs, or as movable windows that can sit side by side.

It answers to the parts of the QTabWidget interface the screens use, so a screen does not need to know which
view is on. A screen can also be moved out to a window of its own, for example for a second monitor.
"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QMainWindow, QMdiArea, QMdiSubWindow, QTabBar


class _Window(QMdiSubWindow):
    def __init__(self, area):
        super().__init__()
        self.area = area

    def closeEvent(self, event):
        event.ignore()
        self.area.removeTab(self.area.indexOf(self.widget()))


class _Separate(QMainWindow):
    closed = Signal(object)

    def closeEvent(self, event):
        self.closed.emit(self)
        super().closeEvent(event)


class WorkArea(QMdiArea):
    currentChanged = Signal(int)

    def __init__(self):
        super().__init__()
        self.separate = []
        self._current = None
        self.setViewMode(QMdiArea.TabbedView)
        self.setTabsClosable(True)
        self.setTabsMovable(True)
        self.setDocumentMode(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._tidy_bar()
        self.subWindowActivated.connect(self._activated)

    def _tidy_bar(self):
        for bar in self.findChildren(QTabBar):
            bar.setExpanding(False)
            bar.setUsesScrollButtons(True)
            bar.setAccessibleName("Open screens")

    def _activated(self, window):
        if window is not None and window.widget() is not None and window.widget() is not self._current:
            self._current = window.widget()
            self.currentChanged.emit(self.indexOf(self._current))

    # --- the QTabWidget interface used by the screens -------------------------------------
    def count(self):
        return len(self.subWindowList())

    def widget(self, index):
        windows = self.subWindowList()
        return windows[index].widget() if 0 <= index < len(windows) else None

    def indexOf(self, page):
        return next((i for i, window in enumerate(self.subWindowList()) if window.widget() is page), -1)

    def tabText(self, index):
        return self.subWindowList()[index].windowTitle()

    def currentWidget(self):
        return self._current if self.indexOf(self._current) >= 0 else self.widget(self.count() - 1)

    def currentIndex(self):
        return self.indexOf(self.currentWidget())

    def addTab(self, page, title):
        window = _Window(self)
        window.setWidget(page)
        window.setWindowTitle(title)
        blank = QPixmap(16, 16)
        blank.fill(Qt.transparent)
        window.setWindowIcon(QIcon(blank))
        self.addSubWindow(window)
        window.resize(820, 560)
        window.showMaximized() if self.viewMode() == QMdiArea.TabbedView else window.show()
        return self.indexOf(page)

    def setCurrentIndex(self, index):
        page = self.widget(index)
        if page is None:
            return
        self.setActiveSubWindow(self.subWindowList()[index])
        if page is not self._current:  # Qt sends no activation while the main window is hidden
            self._current = page
            self.currentChanged.emit(index)

    def setCurrentWidget(self, page):
        self.setCurrentIndex(self.indexOf(page))

    def removeTab(self, index):
        page = self.widget(index)
        if page is None:
            return
        window = self.subWindowList()[index]
        was_current = page is self.currentWidget()
        window.setWidget(None)  # the screen itself stays alive, as with a tab widget
        page.setParent(None)
        self.removeSubWindow(window)
        window.deleteLater()
        if was_current:
            self._current = None
            if self.count():
                self.setCurrentIndex(self.count() - 1)

    def clear(self):
        while self.count():
            self.removeTab(self.count() - 1)
        for window in list(self.separate):
            window.close()

    # --- windows --------------------------------------------------------------------------
    def pages(self):
        """Every open screen, in this area or in a window of its own."""
        return [self.widget(i) for i in range(self.count())] + [w.centralWidget() for w in self.separate]

    def show_tabs(self):
        self.setViewMode(QMdiArea.TabbedView)
        self._tidy_bar()
        for window in self.subWindowList():
            window.showMaximized()

    def show_windows(self, arrange="tile"):
        page = self.currentWidget()
        self.setViewMode(QMdiArea.SubWindowView)
        for window in self.subWindowList():
            window.showNormal()
        self.tileSubWindows() if arrange == "tile" else self.cascadeSubWindows()
        self.setCurrentWidget(page)

    def move_to_own_window(self, page):
        title = self.tabText(self.indexOf(page))
        self.removeTab(self.indexOf(page))
        window = _Separate()
        window.setWindowTitle(f"{title} - Aera")
        window.setCentralWidget(page)
        window.resize(980, 700)
        window.closed.connect(lambda closed: self.separate.remove(closed) if closed in self.separate else None)
        self.separate.append(window)
        page.show()
        window.show()
        return window

    def bring_forward(self, page):
        for window in self.separate:
            if window.centralWidget() is page:
                window.show()
                window.raise_()
                window.activateWindow()
                return
        self.setCurrentWidget(page)
