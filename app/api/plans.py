"""관람 계획 관리 API 라우터 (F3015 ~ F3017)."""
from fastapi import APIRouter, HTTPException

from ..schemas import PlanIn, PlanOut
from ..store import (
    create_plan_record,
    delete_plan_record,
    get_plan_record,
    list_plan_records,
    update_plan_record,
)

router = APIRouter(prefix="/api/plans", tags=["plans"])
NOT_FOUND = "그런 관람 계획이 없습니다."


@router.post("", response_model=PlanOut, status_code=201)
def create_plan(plan: PlanIn):
    return create_plan_record(plan.model_dump())


@router.get("", response_model=list[PlanOut])
def list_plans():
    return list_plan_records()


@router.get("/{plan_id}", response_model=PlanOut)
def get_plan(plan_id: int):
    found = get_plan_record(plan_id)
    if not found:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return found


@router.put("/{plan_id}", response_model=PlanOut)
def update_plan(plan_id: int, plan: PlanIn):
    updated = update_plan_record(plan_id, plan.model_dump())
    if not updated:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return updated


@router.delete("/{plan_id}", status_code=204)
def delete_plan(plan_id: int):
    if not delete_plan_record(plan_id):
        raise HTTPException(status_code=404, detail=NOT_FOUND)