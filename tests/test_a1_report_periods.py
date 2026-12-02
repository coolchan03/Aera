import unittest
from app.services.a1_report_periods import selected_year_columns, selected_period_summary, selected_period_label

class SelectedYearsTests(unittest.TestCase):
    def test_preserves_order_and_whole_years(self):
        cols = selected_year_columns('2025, 2022,2024')
        self.assertEqual([c['name'] for c in cols], ['2025','2022','2024'])
        self.assertEqual(cols[2]['end_date'], '2024-12-31')
        self.assertEqual(selected_period_label(cols), 'Selected calendar years: 2025, 2022, 2024')

    def test_date_boundaries(self):
        cols = selected_year_columns('0001,9999')
        self.assertEqual(cols[0]['start_date'], '0001-01-01')
        self.assertEqual(cols[1]['end_date'], '9999-12-31')

    def test_invalid_and_duplicate(self):
        for bad in ('', '2024,2024','2024,','0000','202','20240','-001','2024.0','２０２４','2024/2025',None):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                selected_year_columns(bad)

    def test_cap(self):
        self.assertEqual(len(selected_year_columns(','.join(str(y) for y in range(1900,1960)))),60)
        with self.assertRaises(ValueError):
            selected_year_columns(','.join(str(y) for y in range(1900,1961)))

    def test_sum_disjoint_only_and_decimal_boundary(self):
        cols = selected_year_columns('2025,2022,2024')
        def run(c, amount, other):
            return dict(start_date=c['start_date'],end_date=c['end_date'],basis='cash',basis_note=c['name'], income=[{'account_id':1,'amount':amount}],expenses=other, net_income=amount)
        runs = [run(cols[0],0.1,[{'account_id':3,'amount':0.2}]),run(cols[1],0.2,[]),run(cols[2],-0.05,[{'account_id':3,'amount':-0.2}])]
        summary = selected_period_summary(cols,runs,['income','expenses'],['net_income'])
        self.assertEqual(summary['income'], [{'account_id':1,'amount':0.25}])
        self.assertEqual(summary['expenses'], [{'account_id':3,'amount':0.0}])
        self.assertEqual(summary['net_income'],0.25)
        self.assertEqual(summary['start_date'],'2022-01-01')
        self.assertEqual(summary['end_date'],'2025-12-31')
        self.assertEqual(summary['basis_note'],'2025')
        self.assertEqual(runs[0]['income'][0]['amount'],0.1)

    def test_mismatch_fails(self):
        cols = selected_year_columns('2022,2024')
        with self.assertRaises(ValueError):
            selected_period_summary(cols,[],[],[])
        with self.assertRaises(ValueError):
            selected_period_summary(cols,[{'start_date':'2023-01-01','end_date':'2023-12-31'}]*2,[],[])

if __name__ == '__main__': unittest.main()
