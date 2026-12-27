"""2026 independent reference cases for Aera. Run with Python 3.10+.
Only regular nonnegative payments and already-classified wage inputs.
No posting, filing, or automatic assignment of jurisdiction, coverage or rates.
See Aera_Implementation_Manual.md for scope, source links and exceptions.
"""
from decimal import Decimal as D, ROUND_HALF_UP
from collections import defaultdict
import unittest

CENT=D(".01")

def amount(x):
    if isinstance(x,(float,bool)) or x is None:
        raise ValueError("Supply an exact amount, including explicit zero")
    v=D(x)
    if not v.is_finite() or v<0:
        raise ValueError("Expected finite, nonnegative input")
    return v

def cents(x):
    return x.quantize(CENT,ROUND_HALF_UP)

def money(x):
    v=amount(x)
    if cents(v)!=v:
        raise ValueError("Expected cents")
    return v

def percent(wages,rate):
    p=amount(rate)
    if p>100:
        raise ValueError("Rate must be in percentage points")
    return cents(money(wages)*p/100)

def portion(prior,now,cap):
    prior,now,cap=map(money,(prior,now,cap))
    return min(now,max(D(0),cap-prior))

def ui_quarter(opening,payments,cap,rate):
    """One employer/account/state/year/rate segment. Include explicit opening zero.
    payments = (unique event key, stable employee ID, covered wages) tuples.
    Quarter-level extension for rate times aggregate taxable wages.
    """
    seen=set()
    wages=defaultdict(D)
    for event,worker,gross in payments:
        if not event or event in seen or not worker:
            raise ValueError("Missing identity or duplicate event")
        seen.add(event)
        wages[worker]+=money(gross)
    base=money(cap)
    if not base:
        raise ValueError("Missing wage limit")
    rows={}
    for worker,gross in wages.items():
        taxable=portion(opening[worker],gross,base)
        rows[worker]=(gross,gross-taxable,taxable)
    gross,excess,taxable=(sum((r[i] for r in rows.values()),D(0)) for i in range(3))
    return rows,gross,excess,taxable,percent(taxable,rate)

def de_uc8(opening,payments,rate,credit,interest,penalty):
    _,gross,excess,taxable,due=ui_quarter(opening,payments,14500,rate)
    credit,interest,penalty=map(money,(credit,interest,penalty))
    if credit>due:
        raise ValueError("Review unapplied credit with agency")
    return {2:gross,3:excess,4:taxable,5:due,6:credit,7:due-credit,
            8:interest,9:penalty,10:due-credit+interest+penalty}

def de_frequency(lookback):
    if lookback is None: # confirmed new filer only
        return 'monthly'
    v=money(lookback)
    return 'quarterly' if v<=6020 else 'monthly' if v<=33460 else 'eighth-monthly'

def de_leave(covered_count,eligible_wages,employee_fraction):
    """Standard mandatory public plan only, prevalidated count and capped wages."""
    if type(covered_count)!=int or covered_count<0:
        raise ValueError("Invalid count")
    fraction=amount(employee_fraction)
    if fraction>D(".5"):
        raise ValueError("Employee fraction exceeds half")
    if covered_count<10:
        raise ValueError("Review voluntary coverage before calculating")
    total=percent(eligible_wages,".32" if covered_count<25 else ".80")
    # Do not take more than half of an odd cent total in this illustration.
    employee=min(cents(total*fraction),(total//(2*CENT))*CENT)
    return employee,total-employee

def fica(ss_ytd,med_ytd,ss_now,med_now):
    social=percent(portion(ss_ytd,ss_now,184500),"6.2")
    medicare=percent(med_now,"1.45")
    additional=percent(money(med_now)-portion(med_ytd,med_now,200000),".9")
    return social,medicare,additional

def indiana_boundary(wages):
    """WH-4 counts 5, 3, 1, 2. Weekly, 1 percent example county."""
    taxable=max(D(0),money(wages)-sum(map(D,["96.15","86.54","28.85","115.38"])))
    return percent(taxable,"2.95"),percent(taxable,1)

def ma_regular(wage,periods,exemptions,eligible_now,already_used,hoh=False,blind=False):
    """Circular M p12 regular cases only. Single blindness credit at most.
    No voluntary extra withholding. Year-to-date input is deduction used.
    """
    factors={52:(154,85,19,66,'2.31','2.12'),26:(308,169,38,131,'4.62','4.23'),
             27:(308,169,38,131,'4.62','4.23'),24:(333,183,42,141,'5','4.58'),
             12:(667,367,83,284,'10','9.17')}
    floor,one,slope,intercept,h,b=factors[periods]
    w=money(wage)
    if type(exemptions)!=int or exemptions<0 or money(already_used)>2000:
        raise ValueError("Review M-4 or deduction history")
    deduction=portion(already_used,eligible_now,2000)
    if exemptions and w<floor:
        return D('0.00')
    factor=0 if not exemptions else one if exemptions==1 else slope*exemptions+intercept
    annual=max(D(0),w-deduction-factor)*periods
    tax=annual*D('.05')+max(D(0),annual-1107750)*D('.04')
    return cents(max(D(0),tax/periods-(D(h) if hoh else 0)-(D(b) if blind else 0)))

# FYI-104 (2026), tables 1–4. Number = table, a single, b married, c head of household.
# Dollar strings: exclusive lower, inclusive upper (0 unbounded), base, percentage.
# https://klvg4oyd4j.execute-api.us-west-2.amazonaws.com/prod/PublicFiles/34821a9573ca43e7b06dfad20f5183fd/99f34f8c-568d-42ab-8569-659e31586239/FYI-104%202026.pdf
TABLES = {
    "1a": [["155","261","0","1.5"],["261","395","1.59","3.2"],["395","472","5.89","3.2"],["472","645","8.36","4.3"],["645","799","15.80","4.3"],["799","1126","22.41","4.7"],["1126","1434","37.78","4.7"],["1434","4193","52.24","4.9"],["4193","0","187.46","5.9"]],
    "1b": [["310","463","0","1.5"],["463","617","2.31","3.2"],["617","790","7.23","3.2"],["790","1098","12.77","4.3"],["1098","1271","26.00","4.3"],["1271","1963","33.44","4.7"],["1963","2233","65.98","4.7"],["2233","6367","78.63","4.9"],["6367","0","281.23","5.9"]],
    "1c": [["232","386","0","1.5"],["386","540","2.31","3.2"],["540","713","7.23","3.2"],["713","1021","12.77","4.3"],["1021","1194","26.00","4.3"],["1194","1886","33.44","4.7"],["1886","2155","65.98","4.7"],["2155","6290","78.63","4.9"],["6290","0","281.23","5.9"]],
    "2a": [["310","521","0","1.5"],["521","790","3.17","3.2"],["790","944","11.79","3.2"],["944","1290","16.71","4.3"],["1290","1598","31.60","4.3"],["1598","2252","44.83","4.7"],["2252","2867","75.56","4.7"],["2867","8387","104.48","4.9"],["8387","0","374.92","5.9"]],
    "2b": [["619","927","0","1.5"],["927","1235","4.62","3.2"],["1235","1581","14.46","3.2"],["1581","2196","25.54","4.3"],["2196","2542","52.00","4.3"],["2542","3927","66.88","4.7"],["3927","4465","131.96","4.7"],["4465","12735","157.27","4.9"],["12735","0","562.46","5.9"]],
    "2c": [["464","772","0","1.5"],["772","1080","4.62","3.2"],["1080","1426","14.46","3.2"],["1426","2041","25.54","4.3"],["2041","2388","52.00","4.3"],["2388","3772","66.88","4.7"],["3772","4311","131.96","4.7"],["4311","12580","157.27","4.9"],["12580","0","562.46","5.9"]],
    "3a": [["335","565","0","1.5"],["565","856","3.44","3.2"],["856","1023","12.77","3.2"],["1023","1398","10.18","4.3"],["1398","1731","34.23","4.3"],["1731","2440","48.56","4.7"],["2440","3106","81.85","4.7"],["3106","9085","113.19","4.9"],["9085","0","406.17","5.9"]],
    "3b": [["671","1004","0","1.5"],["1004","1338","5.00","3.2"],["1338","1713","15.67","3.2"],["1713","2379","27.67","4.3"],["2379","2754","56.33","4.3"],["2754","4254","72.46","4.7"],["4254","4838","142.96","4.7"],["4838","13796","170.38","4.9"],["13796","0","609.33","5.9"]],
    "3c": [["503","836","0","1.5"],["836","1170","5.00","3.2"],["1170","1545","15.67","3.2"],["1545","2211","27.67","4.3"],["2211","2586","56.33","4.3"],["2586","4086","72.46","4.7"],["4086","4670","142.96","4.7"],["4670","13628","170.38","4.9"],["13628","0","609.33","5.9"]],
    "4a": [["671","1129","0","1.5"],["1129","1713","6.88","3.2"],["1713","2046","25.54","3.2"],["2046","2796","36.21","4.3"],["2796","3463","68.46","4.3"],["3463","4879","97.13","4.7"],["4879","6213","163.71","4.7"],["6213","18171","226.38","4.9"],["18171","0","812.33","5.9"]],
    "4b": [["1342","2008","0","1.5"],["2008","2675","10.00","3.2"],["2675","3425","31.33","3.2"],["3425","4758","55.33","4.3"],["4758","5508","112.67","4.3"],["5508","8508","144.92","4.7"],["8508","9675","285.92","4.7"],["9675","27592","340.75","4.9"],["27592","0","1218.67","5.9"]],
    "4c": [["1006","1673","0","1.5"],["1673","2340","10.00","3.2"],["2340","3090","31.33","3.2"],["3090","4423","55.33","4.3"],["4423","5173","112.67","4.3"],["5173","8173","144.92","4.7"],["8173","9340","285.92","4.7"],["9340","27256","340.75","4.9"],["27256","0","1218.67","5.9"]],
}

def nm_reference(key, wage, extra="0"):
    value = D(wage)
    if min(value, D(extra)) < 0:
        raise ValueError("Use regular nonnegative payments only")
    tax = D(0)
    for row in TABLES[key]:
        low, high, base, rate = map(D, row)
        if low < value and (not high or value <= high):
            tax = base + (value - low) * rate / 100
            break
    return (tax + D(extra)).quantize(D(".01"), ROUND_HALF_UP)

class Examples(unittest.TestCase):
    def test_delaware(self):
        lines=de_uc8({'a':14200,'b':0,'c':14500},[('x','a',800),('y','b',1000),('z','c',500)],1,3,0,0)
        self.assertEqual(list(lines.values()),[2300,1000,1300,13,3,10,0,0,10])
    def test_cutoffs(self):
        self.assertEqual([de_frequency(x) for x in (None,6020,'6020.01',33460,'33460.01')],
                         ['monthly','quarterly','monthly','monthly','eighth-monthly'])
        for n in (10,24):
            self.assertEqual(de_leave(n,1000,'.5'),(D('1.60'),D('1.60')))
        self.assertEqual(de_leave(25,1000,'.5'),(4,4))
        self.assertRaises(ValueError,de_leave,9,1000,0)
        self.assertRaises(ValueError,de_leave,25,1000,'.51')
    def test_caps(self):
        for cap in (7000,9000,14000,14500,43700,184500):
            for ytd,expected in [(cap-200,200),(cap,0),(cap+1,0),(0,600)]:
                self.assertEqual(portion(ytd,600,cap),expected)
        self.assertEqual(percent(portion(43500,2000,43700),2),4)
        self.assertEqual(percent(portion(43500,2000,45400),2),38)
    def test_mississippi(self):
        _,gross,excess,taxable,ui=ui_quarter({'A':13800},[('a','A',600)],14000,1)
        self.assertEqual((gross,excess,taxable,ui),(600,400,200,2))
        self.assertEqual(ui+percent(taxable,'.2'),D('2.40'))
    def test_quarter_rounding(self):
        pays=[('1','A','.49'),('2','A','.49')]
        self.assertEqual(ui_quarter({'A':0},pays,9000,1)[-1],D('.01'))
        self.assertEqual(percent('.49',1)*2,0)
    def test_fica(self):
        self.assertEqual(fica(184000,184000,1000,1000),(31,D('14.50'),0))
        self.assertEqual(fica(199800,199800,1000,1000),(0,D('14.50'),D('7.20')))
    def test_indiana(self):
        self.assertEqual(indiana_boundary('800.30'),(D('13.96'),D('4.73')))
    def test_ma(self):
        self.assertEqual(ma_regular(1000,52,1,'76.50',1990),D('45.25'))
        self.assertEqual(ma_regular(153,52,1,0,0),0)
        self.assertEqual(ma_regular(100000,12,0,0,2000),D('5307.50'))
    def test_nm(self):
        self.assertEqual(nm_reference('1b','1000','20'),D('41.80'))
        self.assertEqual(len(TABLES),12)
        for key,rows in TABLES.items():
            self.assertEqual(len(rows),9)
            for i,(low,high,base,rate) in enumerate(rows):
                if i:
                    self.assertEqual(rows[i-1][1],low)
                self.assertEqual(nm_reference(key,D(low)+CENT),D(base))
    def test_missing(self):
        self.assertRaises(KeyError,ui_quarter,{},[('p','A',50)],9000,1)
        self.assertRaises(ValueError,ui_quarter,{'A':0},[('p','A',50)]*2,9000,1)
        for bad in [None,-1,'NaN',.02]:
            self.assertRaises(ValueError,percent,100,bad)

if __name__=='__main__':
    unittest.main()
