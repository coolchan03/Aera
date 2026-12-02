from io import BytesIO
from decimal import Decimal
from unittest import TestCase
from openpyxl import load_workbook
from app.services.a1_report_workbook import balance_sheet_workbook, PERCENT_FORMAT

BASE='Company,Example Company\nReport,Balance Sheet by Year End\nPeriod,"As of 2024-12-31, 2022-12-31 (cash basis; separate snapshots, not additive)"\n\n'
HEAD='Section,Account number,Account name,2024-12-31,2022-12-31,Type\n'
class BalanceWorkbookTests(TestCase):
    def sheet(self,text):
        return load_workbook(BytesIO(balance_sheet_workbook(text))).active
    def test_two_dates_numeric_and_no_additive_total(self):
        ws=self.sheet(BASE+HEAD+'Current Assets,001000,Cash,200.00,100.00,Assets\nTotal Assets,,Total Assets,200.00,100.00,Assets\n,,Liabilities + Equity,200.00,100.00,\n')
        self.assertEqual(ws.title,'Balance Sheet')
        self.assertEqual(ws['B6'].value,'001000')
        self.assertEqual(ws['F6'].value,'Assets')
        self.assertEqual(ws['F6'].data_type,'s')
        self.assertEqual((ws['D6'].value,ws['E6'].value),(200,100))
        self.assertEqual(ws.max_column,6)
        self.assertEqual((ws['D8'].value,ws['E8'].value),(200,100))
    def test_heading_not_mistaken_for_total_due_to_type(self):
        ws=self.sheet(BASE+HEAD+'Assets,,Current Assets,,,Assets\nAssets,0010,Cash,100,50,Assets\n')
        self.assertFalse(ws['C6'].font.bold)
        self.assertEqual(ws['F6'].value,'Assets')
        self.assertIsNone(ws['D6'].value)
    def test_prior_year_percent_and_type(self):
        ws=self.sheet(BASE+'Section,Account number,Account name,Current,Prior year,$ Change,% Change,Type\nCurrent Assets,0001,Cash,125,100,25,25.0%,Assets\n,,Liabilities + Equity,125,100,25,25.0%,\n')
        self.assertEqual(ws['G6'].value,0.25)
        self.assertEqual(ws['G6'].number_format,PERCENT_FORMAT)
        self.assertEqual(ws['H6'].value,'Assets')
    def test_single_date_negative_and_zero(self):
        ws=self.sheet(BASE+'Section,Account number,Account name,Amount,Type\nEquity,3200,Accumulated deficit,-10.01,Equity\nAssets,0010,Cash,0.00,Assets\n')
        self.assertEqual(Decimal(str(ws['D6'].value)),Decimal('-10.01'))
        self.assertEqual(ws['D7'].value,0)
        self.assertEqual(ws['E6'].value,'Equity')
    def test_reject_malformed_type_header_and_financial_cell(self):
        with self.assertRaises(ValueError):balance_sheet_workbook(BASE+HEAD.replace(',Type',',Wrong')+'Assets,01,Cash,200,100,Assets\n')
        with self.assertRaises(ValueError):balance_sheet_workbook(BASE+HEAD+'Assets,01,Cash,=2+2,100,Assets\n')
    def test_precision_and_inert_type(self):
        ws=self.sheet(BASE+HEAD+'Assets,01,=1+1,10000000000000.01,0,=2+2\n')
        self.assertEqual(ws['D6'].value,'10000000000000.01')
        self.assertEqual(ws['C6'].data_type,'s')
        self.assertEqual(ws['F6'].data_type,'s')
        self.assertIn('1 value(s)',ws['A4'].value)

