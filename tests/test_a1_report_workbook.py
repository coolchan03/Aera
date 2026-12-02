from io import BytesIO
from decimal import Decimal
import unittest
from openpyxl import load_workbook
from app.services.a1_report_workbook import profit_loss_workbook, MONEY_FORMAT, PERCENT_FORMAT

BASE='Company,Example Company\nReport,Profit & Loss by Selected Years\nPeriod,"Selected calendar years: 2022, 2024 (cash basis)"\n\n'
HEADER='Section,Account number,Account name,2022,2024,Total (selected)\n'

class WorkbookTests(unittest.TestCase):
    def workbook(self,text): return load_workbook(BytesIO(profit_loss_workbook(text)))
    def test_selected_years_numeric_and_tie(self):
        ws=self.workbook(BASE+HEADER+'Income,004000,Service income,600.00,125.00,725.00\nExpenses,06000,Expense,5.25,2.00,7.25\n,,Net Income,594.75,123.00,717.75\n').active
        self.assertEqual([ws.cell(5,i).value for i in range(4,7)],['2022','2024','Total (selected)'])
        self.assertEqual(ws['B6'].value,'004000');self.assertEqual(ws['B6'].data_type,'s')
        self.assertEqual(ws['D6'].value,600);self.assertEqual(ws['E6'].value,125)
        self.assertEqual(Decimal(str(ws['F8'].value)),Decimal('717.75'))
        self.assertEqual(ws['D6'].number_format,MONEY_FORMAT)
        self.assertEqual(ws.freeze_panes,'D6');self.assertEqual(ws['A3'].value,'Selected calendar years: 2022, 2024 (cash basis)')
    def test_formula_injection_and_unicode(self):
        ws=self.workbook(BASE.replace('Example Company','=HYPERLINK(""evil"")')+HEADER+'Income,0001,"=1+1, café",0.00,-2.10,-2.10\n,,Net Income,0.00,-2.10,-2.10\n').active
        self.assertEqual(ws['A1'].data_type,'s');self.assertEqual(ws['C6'].data_type,'s')
        self.assertEqual(ws['C6'].value,'=1+1, café');self.assertEqual(ws['E6'].value,-2.1)
        self.assertFalse(any(c.data_type=='f' for row in ws for c in row))
    def test_percent_and_missing_values(self):
        ws=self.workbook(BASE+'Section,Account number,Account name,Current,Prior Year,$ Change,% Change\nIncome,1,Sales,100.00,80.00,20.00,25.0%\n,,Net Income,100.00,80.00,20.00,\n').active
        self.assertEqual(ws['G6'].value,0.25);self.assertEqual(ws['G6'].number_format,PERCENT_FORMAT);self.assertIsNone(ws['G7'].value)
    def test_precision_preserved_as_text(self):
        ws=self.workbook(BASE+HEADER+'Income,1,Large,10000000000000.01,,10000000000000.01\n').active
        self.assertEqual(ws['D6'].value,'10000000000000.01');self.assertIn('2 value(s)',ws['A4'].value)
    def test_reject_unsupported_cell_text(self):
        for text in ('bad\x00text', 'x'*32768):
            with self.subTest(size=len(text)), self.assertRaises(ValueError):
                profit_loss_workbook(BASE+HEADER+f'Income,1,{text},0.00,0.00,0.00\n')

    def test_reject_bad_layout(self):
        for s in ('wrong', BASE+'Section,Account number,Account name\n',BASE+HEADER+'Income,1,Short,100\n'):
            with self.subTest(value=s),self.assertRaises(ValueError):profit_loss_workbook(s)

if __name__=='__main__':unittest.main()
