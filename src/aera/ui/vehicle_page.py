"""Mileage and vehicles screen: saved vehicles, trips and a yearly business-use summary.

Vehicles and trips are saved in the company file's "vehicles" record group (aera.vehicle_store).
The demo company keeps its own records and stays labelled [DEMO]. A deduction is shown only
when the user types the rate and its source; nothing here posts to the ledger.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from aera import vehicle_store
from aera.vehicle_store import VehicleStoreError
from aera.storage import CompanyStore

VEHICLE_COLUMNS = ("Name", "Description", "Status", "Trips", "Business miles")
TRIP_COLUMNS = ("Date", "Vehicle", "Purpose", "Miles", "Description", "Odometer")
STATUS = ("Vehicles and trips are saved inside this company file. A deduction is shown only when you "
          "type the rate and its source. Nothing posts to the ledger.")
PURPOSE_LABELS = {"business": "Business", "personal": "Personal", "commuting": "Commuting", "other": "Other"}


def _miles_text(value):
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return str(value)
    if number == 0:
        return "0"
    return format(number.normalize(), "f")


class VehicleDialog(QDialog):
    """New or edited vehicle: name, description and active flag."""

    def __init__(self, vehicle=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit vehicle" if vehicle is not None else "New vehicle")
        form = QFormLayout(self)
        self.name = QLineEdit()
        self.name.setPlaceholderText("required")
        self.description = QLineEdit()
        self.active = QCheckBox("Active")
        self.active.setChecked(True)
        if vehicle is not None:
            self.name.setText(vehicle.get("name", ""))
            self.description.setText(vehicle.get("description", ""))
            self.active.setChecked(bool(vehicle.get("active", True)))
        form.addRow("Name", self.name)
        form.addRow("Description", self.description)
        form.addRow("", self.active)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"name": self.name.text(), "description": self.description.text(),
                "active": self.active.isChecked()}


class TripDialog(QDialog):
    """New trip: vehicle, date, purpose, miles, description and optional odometer readings."""

    def __init__(self, vehicles, parent=None):
        super().__init__(parent)
        self.setWindowTitle("New trip")
        form = QFormLayout(self)
        self.vehicle = QComboBox()
        for vehicle in vehicles:
            self.vehicle.addItem(vehicle["name"], vehicle["vehicle_id"])
        self.date = QLineEdit(date.today().isoformat())
        self.purpose = QComboBox()
        for key in ("business", "personal", "commuting", "other"):
            self.purpose.addItem(PURPOSE_LABELS[key], key)
        self.miles = QLineEdit()
        self.description = QLineEdit()
        self.description.setPlaceholderText("required")
        self.odometer_start = QLineEdit()
        self.odometer_start.setPlaceholderText("optional whole number")
        self.odometer_end = QLineEdit()
        self.odometer_end.setPlaceholderText("optional whole number")
        for label, widget in (("Vehicle", self.vehicle), ("Date (YYYY-MM-DD)", self.date),
                              ("Purpose", self.purpose), ("Miles", self.miles),
                              ("Description", self.description), ("Odometer start", self.odometer_start),
                              ("Odometer end", self.odometer_end)):
            form.addRow(label, widget)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"vehicle_id": self.vehicle.currentData(), "date": self.date.text().strip(),
                "purpose": self.purpose.currentData(), "miles": self.miles.text(),
                "description": self.description.text(), "odometer_start": self.odometer_start.text(),
                "odometer_end": self.odometer_end.text()}


class VehiclePage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.vehicles = []
        self.trips = []
        self.heading = QLabel("<h2>Mileage and vehicles</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        self.vehicle_table = QTableWidget(0, len(VEHICLE_COLUMNS))
        self.vehicle_table.setHorizontalHeaderLabels(list(VEHICLE_COLUMNS))
        self.vehicle_table.horizontalHeader().setStretchLastSection(True)
        self.vehicle_table.verticalHeader().setVisible(False)
        self.vehicle_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.vehicle_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.vehicle_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.trip_table = QTableWidget(0, len(TRIP_COLUMNS))
        self.trip_table.setHorizontalHeaderLabels(list(TRIP_COLUMNS))
        self.trip_table.horizontalHeader().setStretchLastSection(True)
        self.trip_table.verticalHeader().setVisible(False)
        self.trip_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.trip_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.trip_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.buttons = {}
        row = QHBoxLayout()
        for label, handler in (("New vehicle...", self._on_new_vehicle), ("Edit vehicle...", self._on_edit_vehicle),
                               ("Delete vehicle", self._on_delete_vehicle), ("New trip...", self._on_new_trip),
                               ("Delete trip", self._on_delete_trip)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            self.buttons[label] = button
            row.addWidget(button)
        row.addStretch(1)
        summary_row = QHBoxLayout()
        self.summary_vehicle = QComboBox()
        self.summary_year = QLineEdit(str(date.today().year))
        self.summary_year.setFixedWidth(70)
        self.summary_rate = QLineEdit()
        self.summary_rate.setPlaceholderText("rate per mile, e.g. 0.67")
        self.summary_source = QLineEdit()
        self.summary_source.setPlaceholderText("source of the rate (authority and year), required with a rate")
        self.summary_button = QPushButton("Compute summary")
        self.summary_button.clicked.connect(self._on_summary)
        for widget in (QLabel("Vehicle"), self.summary_vehicle, QLabel("Year"), self.summary_year,
                       QLabel("Rate"), self.summary_rate, QLabel("Rate source"), self.summary_source,
                       self.summary_button):
            summary_row.addWidget(widget)
        summary_row.addStretch(1)
        self.summary_label = QLabel("No summary computed yet.")
        self.summary_label.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addWidget(QLabel("Vehicles"))
        layout.addWidget(self.vehicle_table)
        layout.addLayout(row)
        layout.addWidget(QLabel("Trips"))
        layout.addWidget(self.trip_table)
        layout.addLayout(summary_row)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    def refresh(self):
        ws = self.window.workspace
        self.vehicle_table.setRowCount(0)
        self.trip_table.setRowCount(0)
        self.vehicles = []
        self.trips = []
        self.summary_vehicle.clear()
        if ws is None:
            self.status.setText(STATUS)
            self.notice.setText("No company is open. Open or create a company to see its vehicles.")
            return
        self.status.setText(("[DEMO] " if ws.demo else "") + STATUS)
        store = CompanyStore(ws.path)
        try:
            self.vehicles = vehicle_store.list_vehicles(store)
            self.trips = vehicle_store.list_trips(store)
        except VehicleStoreError as error:
            self.notice.setText(f"Mileage data not available: {error}")
            return
        names = {v["vehicle_id"]: v["name"] for v in self.vehicles}
        for vehicle in self.vehicles:
            index = self.vehicle_table.rowCount()
            self.vehicle_table.insertRow(index)
            own = [t for t in self.trips if t["vehicle_id"] == vehicle["vehicle_id"]]
            business = vehicle_store.trip_totals(own)["business"]
            values = (vehicle["name"], vehicle["description"], "Active" if vehicle["active"] else "Inactive",
                      str(len(own)), _miles_text(business))
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                if column == 0:
                    cell.setData(Qt.UserRole, vehicle["vehicle_id"])
                self.vehicle_table.setItem(index, column, cell)
            self.summary_vehicle.addItem(vehicle["name"], vehicle["vehicle_id"])
        for trip in self.trips:
            index = self.trip_table.rowCount()
            self.trip_table.insertRow(index)
            odometer = ""
            if trip["odometer_start"] or trip["odometer_end"]:
                odometer = f"{trip['odometer_start'] or '?'} to {trip['odometer_end'] or '?'}"
            values = (trip["date"], names.get(trip["vehicle_id"], trip["vehicle_id"]),
                      PURPOSE_LABELS.get(trip["purpose"], trip["purpose"]), _miles_text(trip["miles"]),
                      trip["description"], odometer)
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                if column == 0:
                    cell.setData(Qt.UserRole, trip["trip_id"])
                self.trip_table.setItem(index, column, cell)
        self.vehicle_table.resizeColumnsToContents()
        self.trip_table.resizeColumnsToContents()
        self.notice.setText("" if self.vehicles or self.trips else "No vehicles or trips saved yet.")

    def _store(self):
        ws = self.window.workspace
        if ws is None:
            raise VehicleStoreError("No company is open. Nothing was changed.")
        return CompanyStore(ws.path)

    def _selected_vehicle(self):
        row = self.vehicle_table.currentRow()
        if row < 0:
            raise VehicleStoreError("Select a vehicle first.")
        vehicle_id = self.vehicle_table.item(row, 0).data(Qt.UserRole)
        match = next((v for v in self.vehicles if v["vehicle_id"] == vehicle_id), None)
        if match is None:
            raise VehicleStoreError("Select a vehicle first.")
        return match

    def _selected_trip(self):
        row = self.trip_table.currentRow()
        if row < 0:
            raise VehicleStoreError("Select a trip first.")
        trip_id = self.trip_table.item(row, 0).data(Qt.UserRole)
        match = next((t for t in self.trips if t["trip_id"] == trip_id), None)
        if match is None:
            raise VehicleStoreError("Select a trip first.")
        return match

    # --- actions -----------------------------------------------------------
    def do_save_vehicle(self, fields, vehicle_id=None):
        try:
            vehicle = vehicle_store.save_vehicle(self._store(), fields, vehicle_id=vehicle_id)
        except (VehicleStoreError, ValueError) as error:
            self.notice.setText(f"Vehicle not saved: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Vehicle saved: {vehicle['name']}.")
        return vehicle

    def do_delete_vehicle(self, vehicle_id):
        try:
            removed = vehicle_store.delete_vehicle(self._store(), vehicle_id)
        except (VehicleStoreError, ValueError) as error:
            self.notice.setText(f"Vehicle not removed: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Vehicle removed: {removed['name']}.")
        return removed

    def do_add_trip(self, fields):
        try:
            trip = vehicle_store.add_trip(self._store(), fields)
        except (VehicleStoreError, ValueError) as error:
            self.notice.setText(f"Trip not saved: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Trip saved: {_miles_text(trip['miles'])} miles on {trip['date']}.")
        return trip

    def do_delete_trip(self, trip_id):
        try:
            removed = vehicle_store.delete_trip(self._store(), trip_id)
        except (VehicleStoreError, ValueError) as error:
            self.notice.setText(f"Trip not removed: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Trip removed: {removed['date']}.")
        return removed

    def do_summary(self, vehicle_id, year, rate=None, rate_source=""):
        """Compute the business-use summary for one vehicle-year. Returns the summary dict or None."""
        try:
            if not isinstance(year, int):
                try:
                    year = int(str(year).strip())
                except (TypeError, ValueError):
                    raise VehicleStoreError("Year must be a four-digit whole number.") from None
            summary = vehicle_store.year_summary(self._store(), vehicle_id, year, rate=rate,
                                                 rate_source=rate_source or "")
        except (VehicleStoreError, ValueError) as error:
            self.summary_label.setText("Summary not available.")
            self.notice.setText(f"Summary not available: {error}")
            return None
        totals = summary["totals"]
        percent = summary["business_use_percent"]
        percent_text = "no miles" if percent is None else f"{percent}%"
        text = (f"{summary['year']} {summary['vehicle_name']}: business {_miles_text(totals['business'])} mi "
                f"of {_miles_text(totals['total'])} mi; business use {percent_text}.")
        if summary["deduction"] is not None:
            text += (f" Deduction at {_miles_text(summary['rate'])} per mile: {summary['deduction']} "
                     f"(rate source: {summary['rate_source']}).")
        else:
            text += f" Deduction not shown: {summary['deduction_reason']}"
        self.summary_label.setText(text)
        self.notice.setText("Summary computed. Nothing was saved or posted.")
        return summary

    # --- dialogs -----------------------------------------------------------
    def _on_new_vehicle(self):
        dialog = VehicleDialog(None, self)
        if dialog.exec() == QDialog.Accepted:
            self.do_save_vehicle(dialog.values())

    def _on_edit_vehicle(self):
        try:
            vehicle = self._selected_vehicle()
        except VehicleStoreError as error:
            self.notice.setText(str(error))
            return
        dialog = VehicleDialog(vehicle, self)
        if dialog.exec() == QDialog.Accepted:
            self.do_save_vehicle(dialog.values(), vehicle_id=vehicle["vehicle_id"])

    def _on_delete_vehicle(self):
        try:
            vehicle = self._selected_vehicle()
        except VehicleStoreError as error:
            self.notice.setText(str(error))
            return
        self.do_delete_vehicle(vehicle["vehicle_id"])

    def _on_new_trip(self):
        if not self.vehicles:
            self.notice.setText("Add a vehicle first. Nothing was saved.")
            return
        dialog = TripDialog(self.vehicles, self)
        if dialog.exec() == QDialog.Accepted:
            self.do_add_trip(dialog.values())

    def _on_delete_trip(self):
        try:
            trip = self._selected_trip()
        except VehicleStoreError as error:
            self.notice.setText(str(error))
            return
        self.do_delete_trip(trip["trip_id"])

    def _on_summary(self):
        vehicle_id = self.summary_vehicle.currentData()
        if not vehicle_id:
            self.notice.setText("Add a vehicle first. Nothing was saved.")
            return
        self.do_summary(vehicle_id, self.summary_year.text().strip(), rate=self.summary_rate.text(),
                        rate_source=self.summary_source.text())
