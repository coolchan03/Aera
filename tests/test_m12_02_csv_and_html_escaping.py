"""M12.02: CSV Unicode and quoting, formula neutralization, and HTML escaping.

The expected cell values are written out here, not read back from the
exporter. The CSV is parsed with the stdlib reader, the way a spreadsheet
or importer reads it. HTML escaping is checked by the Jinja autoescape audit
tests, which run alongside this file.
"""

import csv
import io

from app.models.contacts import Customer
from app.services.csv_export import export_customers

NAMES = [
    "Café Ñandú 東京",  # Unicode
    'Smith, "Bob" & Co',  # comma and embedded quotes
    "=HYPERLINK(\"http://example.test\")",  # formula injection
    "+15551234567",  # a phone-like name must stay text
]


def _rows(text):
    return list(csv.reader(io.StringIO(text)))


def test_customer_csv_reads_back_unicode_quotes_and_formulas_as_text(db_session):
    for name in NAMES:
        db_session.add(Customer(name=name, is_active=True))
    db_session.commit()

    rows = _rows(export_customers(db_session))
    header, body = rows[0], rows[1:]
    name_col = header.index("Name")
    names = [r[name_col] for r in body]

    # Unicode survives the round trip unchanged
    assert "Café Ñandú 東京" in names
    # a comma and quotes stay inside one cell, the quotes doubled on disk
    assert 'Smith, "Bob" & Co' in names
    # a leading "=" is neutralized with an apostrophe, so it is not a formula
    assert "'=HYPERLINK(\"http://example.test\")" in names
    # a phone-shaped name starting with "+" is kept as text, with the guard
    assert "'+15551234567" in names
    # every row keeps the header's number of cells
    assert all(len(r) == len(header) for r in body)


def test_the_raw_csv_quotes_the_comma_and_doubles_the_quote(db_session):
    db_session.add(Customer(name='Smith, "Bob" & Co', is_active=True))
    db_session.commit()
    text = export_customers(db_session)
    assert '"Smith, ""Bob"" & Co"' in text
