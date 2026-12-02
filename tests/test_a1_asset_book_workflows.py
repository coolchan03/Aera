"""Book-only asset previews, history and disposal through the native API."""
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.models.accounts import Account, AccountType
from app.models.fixed_assets import FixedAsset
from app.models.settings import Settings
from app.models.transactions import Transaction, TransactionLine
from app.services.accounting import create_journal_entry
from app.services.bank_register import gl_balance

BASE = "/api/fixed-assets"
D = Decimal


def ok(resp, status=200):
    assert resp.status_code == status, resp.text
    return resp.json()


@pytest.fixture
def book_accounts(db_session):
    prefix = "A1 asset " + str(uuid4())[:8] + " "
    result = {}
    for name, kind, bank_kind in [
        ("cost", AccountType.ASSET, None), ("accum", AccountType.ASSET, None),
        ("expense", AccountType.EXPENSE, None), ("bank", AccountType.ASSET, "bank"),
        ("liability", AccountType.LIABILITY, None),
    ]:
        a = Account(name=prefix+name, account_type=kind, bank_kind=bank_kind, is_active=True)
        db_session.add(a)
        db_session.flush()
        result[name] = a.id
    db_session.commit()
    return result


def create_type(client, accounts, **changes):
    body = {"name": "Book equipment " + str(uuid4()), "asset_account_id": accounts["cost"],
            "accumulated_depreciation_account_id": accounts["accum"],
            "depreciation_expense_account_id": accounts["expense"], "effective_life_years": "5"}
    return ok(client.post(BASE+"/types", json=body | changes), 201)


def create_asset(client, accounts, typ=None, **changes):
    typ = typ or create_type(client, accounts)
    payload = {"name": "Book plotter", "asset_type_id": typ["id"], "purchase_date": "2024-01-15",
               "placed_in_service_date": "2024-03-01", "purchase_price": "12000.00", "salvage_value": "2400.00",
               "acquisition": {"method": "paid_from", "account_id": accounts["bank"]}}
    return ok(client.post(BASE, json=payload | changes), 201)


def path(asset, suffix=""):
    return f"{BASE}/{asset['id']}{suffix}"


def preview_run(client, day="2024-06-01"):
    return ok(client.post(BASE+"/run-depreciation/preview", json={"run_date": day}))


def run(client, day="2024-06-01", token=None):
    return client.post(BASE+"/run-depreciation", json={"run_date": day, "expected_preview_token": token})


def sale_body(accounts, **changes):
    return {"disposal_date": "2024-09-01", "proceeds": "11500.00", "deposit_account_id": accounts["bank"],
            "catch_up_depreciation": True} | changes


def sale_preview(client, asset, payload):
    return ok(client.post(path(asset,"/dispose/preview"), json=payload))


def sale(client, asset, payload, preview):
    return client.post(path(asset,"/dispose"), json=payload | {"expected_preview_token": preview["preview_token"]})


def history(client, asset):
    return ok(client.get(path(asset,"/book-history")))


def evidence(db):
    db.expire_all()
    return (db.query(Transaction.id, Transaction.date, Transaction.source_type, Transaction.source_id).order_by(Transaction.id).all(),
            db.query(TransactionLine.id, TransactionLine.account_id, TransactionLine.debit, TransactionLine.credit).execution_options(ledger_basis="all").order_by(TransactionLine.id).all(),
            db.query(FixedAsset.id, FixedAsset.status, FixedAsset.accumulated_depreciation, FixedAsset.last_depreciation_date,
                     FixedAsset.disposal_date, FixedAsset.disposal_proceeds).order_by(FixedAsset.id).all(),
            db.query(Account.id, Account.balance).order_by(Account.id).all())


def test_nondepreciable_type_can_retire_without_depreciation_accounts(client, db_session, book_accounts):
    t=create_type(client,book_accounts,book_depreciable=False,effective_life_years=None,
                  accumulated_depreciation_account_id=None,depreciation_expense_account_id=None)
    a=create_asset(client,book_accounts,t,salvage_value="0")
    assert a["book_depreciable"] is False
    before=evidence(db_session)
    r=preview_run(client,"2026-12-31")
    assert r["assets"][0]["reason"]=="nondepreciable" and r["total_depreciation"]=="0.00"
    assert ok(run(client,"2026-12-31",r["preview_token"]))=={"posted":0,"skipped":1,"total":0}
    assert evidence(db_session)==before
    payload=sale_body(book_accounts,proceeds="0.00",deposit_account_id=None)
    p=sale_preview(client,a,payload)
    assert p["proposed_depreciation"]=="0.00" and p["gain_loss"]=="-12000.00"
    assert evidence(db_session)==before
    posted=ok(sale(client,a,payload,p))
    assert posted["depreciation_transaction_id"] is None and posted["gain_loss"]==-12000
    h=history(client,a)
    assert h["active_register_carrying_value"]=="0.00" and h["disposal"]["carrying_value"]=="12000.00"
    assert h["disposal"]["gain_loss"]=="-12000.00" and h["history_status"]=="linked_journals_match"
    assert db_session.query(Transaction).filter_by(source_type="depreciation").count()==0
    assert gl_balance(db_session,book_accounts["cost"])==D("0")


def test_nondepreciable_opening_charge_and_existing_classification_change_refused(client,db_session,book_accounts):
    t=create_type(client,book_accounts,book_depreciable=False)
    before=evidence(db_session)
    r=client.post(BASE,json={"name":"Land","asset_type_id":t["id"],"purchase_date":"2020-01-01",
                            "purchase_price":"12000","acquisition":{"method":"opening_balance","as_of":"2024-01-01","accumulated_depreciation":"1.00"}})
    assert r.status_code==400 and evidence(db_session)==before
    a=create_asset(client,book_accounts,t)
    before=evidence(db_session)
    assert client.put(BASE+f"/types/{t['id']}",json={"book_depreciable":True}).status_code==409
    assert history(client,a)["book_depreciable"] is False and evidence(db_session)==before


def test_preview_native_amount_read_only_and_replay_safe(client,db_session,book_accounts):
    a=create_asset(client,book_accounts)
    before=evidence(db_session)
    r=preview_run(client)
    assert r["total_depreciation"]=="480.00" and r["assets"][0]["carrying_value_after"]=="11520.00"
    assert r["posting_count"]==1 and r["book_only"] and not r["ledger_posted"]
    assert preview_run(client)["preview_token"]==r["preview_token"] and evidence(db_session)==before
    assert ok(run(client,token=r["preview_token"]))=={"posted":1,"skipped":0,"total":480}
    h=history(client,a)
    assert h["linked_posted_depreciation"]=="480.00" and h["linked_opening_depreciation"]=="0.00"
    assert h["unexplained_accumulated_difference"]=="0.00" and not h["warnings"]
    assert h["annual"]==[{"year":2024,"opening_depreciation":"0.00","posted_depreciation":"480.00"}]
    after=evidence(db_session)
    assert run(client,token=r["preview_token"]).status_code==409 and evidence(db_session)==after
    assert preview_run(client)["posting_count"]==0


def test_rate_or_asset_change_invalidates_review(client,db_session,book_accounts):
    t=create_type(client,book_accounts)
    a=create_asset(client,book_accounts,t)
    p=preview_run(client)
    ok(client.put(BASE+f"/types/{t['id']}",json={"effective_life_years":"4"}))
    before=evidence(db_session)
    assert run(client,token=p["preview_token"]).status_code==409 and evidence(db_session)==before
    p=preview_run(client)
    assert p["total_depreciation"]=="600.00"
    assert run(client,"2024-07-01",p["preview_token"]).status_code==409
    ok(client.put(path(a),json={"name":"Renamed equipment"}))
    assert run(client,token=p["preview_token"]).status_code==409


def test_reviewed_catch_up_disposal_balances_without_tax_evidence(client,db_session,book_accounts):
    a=create_asset(client,book_accounts)
    ok(run(client))
    tax=ok(client.get(path(a,"/tax-evidence")))
    ok(client.put(path(a,"/tax-evidence/2024/US-FED"),json={"expected_asset_source":tax["book_source_token"],
        "expected_revision":0,"classification":"depreciable","classification_reason":"Reviewed business equipment",
        "business_use_percent":"100.00","opening_basis":"12000.00","basis_increases":"0.00","basis_decreases":"0.00",
        "depreciation":"5000.00","source_reference":"Reviewed tax schedule","adjustment_explanation":"","correction_reason":"Initial evidence"}))
    before=evidence(db_session)
    payload=sale_body(book_accounts)
    p=sale_preview(client,a,payload)
    assert p["depreciation_due"]==p["proposed_depreciation"]=="480.00"
    assert p["accumulated_at_disposal"]=="960.00" and p["carrying_value_at_disposal"]=="11040.00"
    assert p["gain_loss"]=="460.00" and p["book_only"] and p["ledger_posted"] is False
    assert evidence(db_session)==before
    assert sale(client,a,payload|{"proceeds":"11501.00"},p).status_code==409 and evidence(db_session)==before
    posted=ok(sale(client,a,payload,p))
    assert posted["final_book_depreciation"]=="480.00" and posted["gain_loss"]==460
    db_session.expire_all()
    for tid in (posted["transaction_id"],posted["depreciation_transaction_id"]):
        txn=db_session.get(Transaction,tid)
        assert txn.date==date(2024,9,1) and txn.source_id==a["id"]
        assert sum(l.debit for l in txn.lines)==sum(l.credit for l in txn.lines)
    assert gl_balance(db_session,book_accounts["cost"])==gl_balance(db_session,book_accounts["accum"])==D("0")
    assert gl_balance(db_session,book_accounts["expense"])==D("960")
    h=history(client,a)
    assert h["disposal"]=={"transaction_id":posted["transaction_id"],"date":"2024-09-01","proceeds":"11500.00","carrying_value":"11040.00","gain_loss":"460.00"}
    assert h["linked_posted_depreciation"]=="960.00" and h["active_register_carrying_value"]=="0.00"
    tax=ok(client.get(path(a,"/tax-evidence")))
    assert tax["tax_records"][0]["remaining_basis"]=="7000.00" and tax["tax_records"][0]["asset_source_status"]=="changed"
    after=evidence(db_session)
    assert sale(client,a,payload,p).status_code==400 and evidence(db_session)==after


def test_sale_without_final_depreciation_legacy_policy(client,db_session,book_accounts):
    a=create_asset(client,book_accounts)
    ok(run(client))
    payload=sale_body(book_accounts,catch_up_depreciation=False)
    p=sale_preview(client,a,payload)
    assert p["proposed_depreciation"]=="0.00" and p["depreciation_due"]=="480.00"
    assert p["gain_loss"]=="-20.00" and any("excludes" in w for w in p["warnings"])
    assert ok(sale(client,a,payload,p))["gain_loss"]==-20
    assert history(client,a)["linked_posted_depreciation"]=="480.00"


@pytest.mark.parametrize("change,status", [
    ({"disposal_date":"2023-12-31"},400),({"proceeds":"-0.01"},422),({"proceeds":"1.001"},422),
    ({"proceeds":"10000000000000.00"},422),({"proceeds":"NaN"},422),({"deposit_account_id":None},400),
    ({"deposit_account_id":2147483647},400),
])
def test_invalid_disposal_preview_and_post_refuse_without_writes(client,db_session,book_accounts,change,status):
    a=create_asset(client,book_accounts)
    before=evidence(db_session)
    payload=sale_body(book_accounts)|change
    for suffix in ("/dispose/preview","/dispose"):
        assert client.post(path(a,suffix),json=payload).status_code==status
    assert evidence(db_session)==before


@pytest.mark.parametrize("key",["cost","accum","liability","expense"])
def test_invalid_deposit_mapping_refused(client,db_session,book_accounts,key):
    a=create_asset(client,book_accounts)
    before=evidence(db_session)
    assert client.post(path(a,"/dispose/preview"),json=sale_body(book_accounts,deposit_account_id=book_accounts[key])).status_code==400
    assert evidence(db_session)==before


def test_backdated_sale_or_stale_history_rejected(client,db_session,book_accounts):
    a=create_asset(client,book_accounts)
    payload=sale_body(book_accounts)
    p=sale_preview(client,a,payload)
    ok(run(client))
    before=evidence(db_session)
    assert sale(client,a,payload,p).status_code==409
    assert client.post(path(a,"/dispose"),json=sale_body(book_accounts,disposal_date="2024-05-31")).status_code==400
    assert evidence(db_session)==before


def test_final_depreciation_and_disposal_roll_back_together(client,db_session,book_accounts,monkeypatch):
    from app.services import fixed_assets
    a=create_asset(client,book_accounts)
    p=sale_preview(client,a,sale_body(book_accounts))
    before=evidence(db_session)
    original=fixed_assets.create_journal_entry
    def fail_sale(*args,**kw):
        if kw.get("source_type")=="asset_disposal":raise HTTPException(409,"Synthetic final journal refusal")
        return original(*args,**kw)
    monkeypatch.setattr(fixed_assets,"create_journal_entry",fail_sale)
    assert sale(client,a,sale_body(book_accounts),p).status_code==409 and evidence(db_session)==before


def test_closed_period_refuses_both_posting_paths(client,db_session,book_accounts):
    a=create_asset(client,book_accounts)
    p=preview_run(client)
    sale_p=sale_preview(client,a,sale_body(book_accounts))
    db_session.add(Settings(key="closing_date",value="2024-09-01"))
    db_session.commit()
    before=evidence(db_session)
    assert run(client,token=p["preview_token"]).status_code==403
    assert sale(client,a,sale_body(book_accounts),sale_p).status_code==403 and evidence(db_session)==before


def test_opening_history_and_unrelated_source_id_excluded(client,db_session,book_accounts):
    a=create_asset(client,book_accounts,purchase_date="2020-01-01",placed_in_service_date="2020-03-01",
        acquisition={"method":"opening_balance","as_of":"2024-01-01","accumulated_depreciation":"3200.00"})
    create_journal_entry(db_session,date(2024,1,1),"Unrelated opening balance",[
        {"account_id":book_accounts["bank"],"debit":D("100"),"credit":0},
        {"account_id":book_accounts["liability"],"debit":0,"credit":D("100")}],source_type="opening_balance",source_id=a["id"])
    db_session.commit()
    ok(run(client,"2024-04-01"))
    h=history(client,a)
    assert h["linked_opening_depreciation"]=="3200.00" and h["linked_posted_depreciation"]=="480.00"
    assert len(h["journals"])==2 and h["unexplained_accumulated_difference"]=="0.00"
    assert h["annual"]==[{"year":2024,"opening_depreciation":"3200.00","posted_depreciation":"480.00"}]
    assert h["history_status"]=="linked_journals_match"


def test_history_exposes_wrong_mapping_without_inventing_depreciation(client,db_session,book_accounts):
    a=create_asset(client,book_accounts)
    ok(run(client))
    ok(client.put(BASE+f"/types/{a['asset_type_id']}",json={"accumulated_depreciation_account_id":book_accounts["cost"]}))
    before=evidence(db_session)
    h=history(client,a)
    assert h["linked_posted_depreciation"]=="0.00" and h["unexplained_accumulated_difference"]=="480.00"
    assert h["history_status"]=="review" and any(j["status"]=="review" for j in h["journals"])
    assert client.post(BASE+"/run-depreciation/preview",json={"run_date":"2024-09-01"}).status_code==400
    assert evidence(db_session)==before


def test_unlinked_purchase_is_unverified_not_invented(client,db_session,book_accounts):
    a=create_asset(client,book_accounts,acquisition=None)
    before=evidence(db_session)
    h=history(client,a)
    assert h["linked_acquisition_cost"]=="0.00" and h["history_status"]=="review" and h["journals"]==[] and h["warnings"]
    assert evidence(db_session)==before


def test_gain_loss_account_collision_blocks_posting(client,db_session,book_accounts):
    a=create_asset(client,book_accounts)
    db_session.add(Account(name="Unrelated operating expense",account_number="7999",account_type=AccountType.EXPENSE))
    db_session.commit()
    before=evidence(db_session)
    assert client.post(path(a,"/dispose/preview"),json=sale_body(book_accounts)).status_code==400
    assert client.post(path(a,"/dispose"),json=sale_body(book_accounts)).status_code==400
    assert evidence(db_session)==before


def test_reconciliation_shared_accounts_once_and_actual_gl_difference(client,db_session,book_accounts):
    t1=create_type(client,book_accounts)
    t2=create_type(client,book_accounts)
    create_asset(client,book_accounts,t1)
    create_asset(client,book_accounts,t2, purchase_price="6000.00", salvage_value="0")
    ok(run(client))
    before=evidence(db_session)
    p=ok(client.get(BASE+"/reports/book-reconciliation"))
    assert evidence(db_session)==before
    assert p["status"]=="mapped_balances_match" and p["active_asset_count"]==2
    assert p["register_cost"]=="18000.00" and p["register_accumulated_depreciation"]=="780.00"
    assert len(p["accounts"])==2
    rows={r["account_id"]:r for r in p["accounts"]}
    assert rows[book_accounts["cost"]]["ledger_debit_balance"]=="18000.00"
    assert len(rows[book_accounts["cost"]]["types"])==2
    assert rows[book_accounts["accum"]]["ledger_debit_balance"]=="-780.00"
    create_journal_entry(db_session,date(2027,1,1),"Synthetic future cost correction",[
        {"account_id":book_accounts["cost"],"debit":D("10.05"),"credit":0},
        {"account_id":book_accounts["bank"],"debit":0,"credit":D("10.05")}],source_type="manual")
    db_session.commit()
    p=ok(client.get(BASE+"/reports/book-reconciliation"))
    r=next(r for r in p["accounts"] if r["account_id"]==book_accounts["cost"])
    assert p["status"]=="review" and r["ledger_less_register"]=="10.05" and r["status"]=="difference"
    assert p["scope"]=="current_register_all_posted_dates" and p["basis"]=="accrual"


def test_reconciliation_does_not_count_disposed_carrying_value(client,db_session,book_accounts):
    a=create_asset(client,book_accounts)
    payload=sale_body(book_accounts)
    p=sale_preview(client,a,payload)
    ok(sale(client,a,payload,p))
    report=ok(client.get(BASE+"/reports/book-reconciliation"))
    assert report["active_asset_count"]==0 and report["register_book_value"]=="0.00"
    assert len(report["accounts"])==2 and report["status"]=="mapped_balances_match"
    assert all(r["expected_debit_balance"]==r["ledger_debit_balance"]=="0.00" for r in report["accounts"])


def test_reconciliation_unmapped_and_cross_role_conflicts_are_not_certified(client,db_session,book_accounts):
    t=create_type(client,book_accounts,asset_account_id=None,accumulated_depreciation_account_id=None)
    create_asset(client,book_accounts,t,acquisition=None)
    report=ok(client.get(BASE+"/reports/book-reconciliation"))
    assert report["status"]=="review" and len(report["unmapped"])==2
    ok(client.put(BASE+f"/types/{t['id']}",json={"asset_account_id":book_accounts["cost"],
        "accumulated_depreciation_account_id":book_accounts["cost"]}))
    report=ok(client.get(BASE+"/reports/book-reconciliation"))
    assert report["status"]=="review" and len(report["accounts"])==1 and report["unmapped"]==[]
    assert report["accounts"][0]["status"]=="mapping_review" and len(report["accounts"][0]["roles"])==2


def test_reconciliation_wrong_account_type_has_no_fake_numeric_balance(client,db_session,book_accounts):
    t=create_type(client,book_accounts,asset_account_id=book_accounts["liability"])
    create_asset(client,book_accounts,t,acquisition=None)
    report=ok(client.get(BASE+"/reports/book-reconciliation"))
    r=next(r for r in report["accounts"] if r["account_id"]==book_accounts["liability"])
    assert r["status"]=="mapping_review" and r["ledger_debit_balance"] is None and r["ledger_less_register"] is None


def test_voided_opening_history_blocks_subsequent_posting(client,db_session,book_accounts):
    a=create_asset(client,book_accounts,purchase_date="2020-01-01",placed_in_service_date="2020-03-01",
        acquisition={"method":"opening_balance","as_of":"2024-01-01","accumulated_depreciation":"3200.00"})
    # Simulate imported or previously voided opening entry through the native
    # reversal convention; the register still claims the old opening amount.
    tx=db_session.query(Transaction).filter_by(source_type="opening_balance",source_id=a["id"]).one()
    create_journal_entry(db_session,date(2024,1,1),"Synthetic opening reversal",[
        {"account_id":l.account_id,"debit":l.credit,"credit":l.debit} for l in tx.lines],source_type="manual_void",source_id=tx.id)
    db_session.commit()
    before=evidence(db_session)
    h=history(client,a)
    assert h["journals"][0]["status"]=="voided" and h["posting_blockers"]
    assert h["unexplained_accumulated_difference"]=="3200.00"
    p=preview_run(client)
    assert p["blocked_count"]==1 and p["posting_count"]==0
    assert p["assets"][0]["reason"]=="history_review_required"
    assert run(client,token=p["preview_token"]).status_code==409
    assert client.post(path(a,"/dispose/preview"),json=sale_body(book_accounts)).status_code==400
    assert evidence(db_session)==before


def test_unrelated_opening_id_never_marks_purchase_posted(client,db_session,book_accounts):
    a=create_asset(client,book_accounts,acquisition=None)
    create_journal_entry(db_session,date(2024,1,15),"Opening balance: Unrelated account",[
        {"account_id":book_accounts["bank"],"debit":D("100"),"credit":0},
        {"account_id":book_accounts["liability"],"debit":0,"credit":D("100")}],source_type="opening_balance",source_id=a["id"])
    db_session.commit()
    assert ok(client.get(path(a)))["posted"] is False and history(client,a)["journals"]==[]


@pytest.mark.parametrize('field,value',[('purchase_price','10.001'),('salvage_value','0.001'),('purchase_price','10000000000000.00'),('purchase_price','NaN')])
def test_asset_api_refuses_precision_loss(client,db_session,book_accounts,field,value):
    t=create_type(client,book_accounts)
    before=evidence(db_session)
    payload={'name':'Precision','asset_type_id':t['id'],'purchase_date':'2024-01-01','purchase_price':'100.00',
        'acquisition':{'method':'paid_from','account_id':book_accounts['bank']}}|{field:value}
    assert client.post(BASE,json=payload).status_code==422 and evidence(db_session)==before


def test_csv_nonfinite_subcent_and_overflow_rows_do_not_abort_other_rows(client,db_session,book_accounts):
    t=create_type(client,book_accounts)
    name=t['name']
    data='name,asset_type,purchase_date,purchase_price,salvage_value\n'+''.join(
        f'{n},{name},2024-01-01,{cost},{salvage}\n' for n,cost,salvage in [
            ('Valid 1','100.00','0'),('Nonfinite','NaN','0'),('Subcent','10.001','0'),
            ('Overflow','10000000000000.00','0'),('Bad salvage','100.00','Infinity'),('Valid 2','250.01','1.00')])
    report=ok(client.post(BASE+'/import-csv',files={'file':('asset.csv',data.encode(),'text/csv')}))
    assert report['imported']==2 and [r['row'] for r in report['errors']]==[3,4,5,6]
    rows=ok(client.get(BASE))
    assert [r['name'] for r in rows]==['Valid 1','Valid 2']
    assert [r['purchase_price'] for r in rows]==[100.0,250.01]
    assert db_session.query(Transaction).count()==0


def projection(client, asset, first="2024-04-01", frequency="monthly", periods=12):
    return client.get(path(asset, "/book-projection"), params={
        "first_run_date": first, "frequency": frequency, "periods": periods,
    })


def test_book_projection_matches_native_postings_and_never_posts(client, db_session, book_accounts):
    asset = create_asset(client, book_accounts)
    before = evidence(db_session)
    p = ok(projection(client, asset, periods=3))
    assert p["book_only"] and not p["ledger_posted"]
    assert p["opening_book_value"] == "12000.00"
    assert p["projected_depreciation"] == "480.00"
    assert p["closing_book_value"] == "11520.00"
    assert [r["projected_depreciation"] for r in p["runs"]] == ["160.00"] * 3
    assert p["annual"] == [{"year": 2024, "projected_depreciation": "480.00"}]
    assert evidence(db_session) == before
    assert history(client, asset)["accumulated"] == "0.00"
    for row in p["runs"]:
        preview = preview_run(client, row["run_date"])
        assert preview["total_depreciation"] == row["projected_depreciation"]
        ok(run(client, row["run_date"], preview["preview_token"]))
    assert history(client, asset)["carrying_value_before_disposal_or_current"] == p["closing_book_value"]


def test_projection_respects_salvage_and_separates_years(client, db_session, book_accounts):
    asset = create_asset(client, book_accounts)
    before = evidence(db_session)
    p = ok(projection(client, asset, first="2024-12-01", frequency="annual", periods=7))
    assert [r["projected_depreciation"] for r in p["runs"]] == [
        "1440.00", "1920.00", "1920.00", "1920.00", "1920.00", "480.00", "0.00",
    ]
    assert p["closing_book_value"] == "2400.00"
    assert p["projected_depreciation"] == "9600.00"
    assert len(p["annual"]) == 7 and sum(D(y["projected_depreciation"]) for y in p["annual"]) == D("9600")
    assert evidence(db_session) == before


def test_declining_balance_projection_uses_selected_run_cadence(client, db_session, book_accounts):
    typ = create_type(client, book_accounts, depreciation_method="declining_balance", annual_rate="0.20")
    asset = create_asset(client, book_accounts, typ)
    before = evidence(db_session)
    monthly = ok(projection(client, asset, periods=2))
    quarterly = ok(projection(client, asset, first="2024-06-01", frequency="quarterly", periods=2))
    assert [r["projected_depreciation"] for r in monthly["runs"]] == ["200.00", "196.67"]
    assert [r["projected_depreciation"] for r in quarterly["runs"]] == ["600.00", "570.00"]
    assert evidence(db_session) == before


def test_forecast_rejects_past_cutoffs_invalid_bounds_and_disposed_asset(client, db_session, book_accounts):
    asset = create_asset(client, book_accounts)
    ok(run(client))
    before = evidence(db_session)
    assert projection(client, asset, first="2024-05-01").status_code == 400
    assert projection(client, asset, periods=121).status_code == 422
    assert projection(client, asset, frequency="weekly").status_code == 422
    assert projection(client, asset, first="9999-12-31", periods=2).status_code == 400
    assert evidence(db_session) == before
    payload = sale_body(book_accounts)
    ok(sale(client, asset, payload, sale_preview(client, asset, payload)))
    after = evidence(db_session)
    assert projection(client, asset, first="2024-10-01").status_code == 400
    assert evidence(db_session) == after


def test_nondepreciable_projection_and_blocked_history(client, db_session, book_accounts):
    typ = create_type(client, book_accounts, book_depreciable=False)
    land = create_asset(client, book_accounts, typ)
    p = ok(projection(client, land, periods=3))
    assert p["projected_depreciation"] == "0.00" and p["closing_book_value"] == "12000.00"
    asset = create_asset(client, book_accounts)
    ok(run(client))
    row = db_session.get(FixedAsset, asset["id"])
    db_session.refresh(row)
    row.accumulated_depreciation += D("1.00")
    db_session.commit()
    before = evidence(db_session)
    assert projection(client, asset, first="2024-07-01").status_code == 400
    assert evidence(db_session) == before


def test_book_history_refuses_cutoff_behind_actual_journals(client, db_session, book_accounts):
    asset = create_asset(client, book_accounts)
    ok(run(client))
    row = db_session.get(FixedAsset, asset["id"])
    db_session.refresh(row)
    row.last_depreciation_date = date(2024, 4, 1)
    db_session.commit()
    before = evidence(db_session)
    h = history(client, asset)
    assert h["unexplained_accumulated_difference"] == "0.00"
    assert any("cutoff precedes" in w for w in h["posting_blockers"])
    review = preview_run(client, "2024-07-01")
    assert review["blocked_count"] == 1
    assert run(client, "2024-07-01", review["preview_token"]).status_code == 409
    assert projection(client, asset, first="2024-07-01").status_code == 400
    assert evidence(db_session) == before
