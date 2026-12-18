"""Assets and loans screen. Not built: the calculators exist, but nothing saves or lists them.

aera.assets, aera.depreciation and aera.loans are in-memory calculators. records_store has no group for
fixed assets or loans, so the company file cannot hold a register yet. This page names each gap and shows
no figures; it does not invent a register.
"""
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

STATUS = "Not built yet: no saved fixed-asset or loan register in the company file."
REASONS = (
    "Fixed assets: aera.assets defines the asset record (cost, dates, business use, improvements) but no "
    "company-file group stores it, so there is no list to show.",
    "Depreciation: aera.depreciation computes straight-line schedules from a given cost, but it is not "
    "linked to any saved asset, so no schedule is shown for a company.",
    "Loans: aera.loans computes amortization, extra principal and allocations from inputs, but no loan "
    "record is saved, so no loan list or balance is shown.",
    "Next step: add asset and loan record groups to the company file, then list them here.",
)


class AssetsLoansPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<h2>Assets and loans</h2>"))
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        for reason in REASONS:
            label = QLabel(reason)
            label.setWordWrap(True)
            layout.addWidget(label)
        layout.addStretch(1)
