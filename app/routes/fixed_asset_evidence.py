"""Routes mounted under the existing fixed asset register and auth boundary."""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.fixed_asset_evidence import JURISDICTIONS, TaxRecordInput, TaxRecordWithdraw, ComponentInput, ComponentRetire
from app.services import fixed_asset_evidence as service

router=APIRouter()
Id=Annotated[int,Path(gt=0,le=2147483647)]
Year=Annotated[int,Path(ge=1900,le=2199)]
Jurisdiction=Annotated[str,Path(min_length=5,max_length=6)]


def supported(jurisdiction):
    if jurisdiction not in JURISDICTIONS:
        raise HTTPException(422,'Select US-FED or a supported US state/DC code. This is evidence storage, not statutory coverage.')


@router.get('/{asset_id}/tax-evidence')
def report(asset_id:Id, db:Session=Depends(get_db)):
    return service.report(db,service.get_asset(db,asset_id))


@router.put('/{asset_id}/tax-evidence/{year}/{jurisdiction}')
def save_tax(asset_id:Id,year:Year,jurisdiction:Jurisdiction,body:TaxRecordInput,db:Session=Depends(get_db)):
    supported(jurisdiction)
    return service.record_tax(db,asset_id,year,jurisdiction,body)


@router.post('/{asset_id}/tax-evidence/{year}/{jurisdiction}/withdraw')
def withdraw(asset_id:Id,year:Year,jurisdiction:Jurisdiction,body:TaxRecordWithdraw,db:Session=Depends(get_db)):
    supported(jurisdiction)
    return service.withdraw_tax(db,asset_id,year,jurisdiction,body)


@router.get('/{asset_id}/tax-evidence/{year}/{jurisdiction}/history')
def history(asset_id:Id,year:Year,jurisdiction:Jurisdiction,
            offset:Annotated[int,Query(ge=0,le=1000000)]=0,
            limit:Annotated[int,Query(ge=1,le=200)]=100,db:Session=Depends(get_db)):
    supported(jurisdiction)
    source=service.snapshot(service.get_asset(db,asset_id))
    return [service.tax_payload(row,source) for row in service.revisions(db,asset_id,year,jurisdiction).offset(offset).limit(limit)]


@router.post('/{asset_id}/components',status_code=201)
def link(asset_id:Id,body:ComponentInput,db:Session=Depends(get_db)):
    return service.link_component(db,asset_id,body)


@router.post('/{asset_id}/components/{link_id}/retire')
def retire(asset_id:Id,link_id:Id,body:ComponentRetire,db:Session=Depends(get_db)):
    return service.retire_component(db,asset_id,link_id,body)
