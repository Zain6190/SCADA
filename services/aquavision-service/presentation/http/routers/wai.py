from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from application.dtos import WaiThresholdsResponse, WaiTodayResponse, WaiValidationResponse
from application.use_cases.get_wai_thresholds import GetWaiThresholdsUseCase
from application.use_cases.get_wai_today import GetWaiTodayUseCase
from application.use_cases.get_wai_validation import GetWaiValidationUseCase
from infrastructure.db.engine import get_session
from infrastructure.db.repositories.wai_validation_repo import WaiValidationRepository

router = APIRouter()


def get_today_use_case(session: Session = Depends(get_session)) -> GetWaiTodayUseCase:
    return GetWaiTodayUseCase(WaiValidationRepository(session))


def get_thresholds_use_case(session: Session = Depends(get_session)) -> GetWaiThresholdsUseCase:
    return GetWaiThresholdsUseCase(WaiValidationRepository(session))


def get_validation_use_case(session: Session = Depends(get_session)) -> GetWaiValidationUseCase:
    return GetWaiValidationUseCase(WaiValidationRepository(session))


@router.get("/wai/today", response_model=WaiTodayResponse)
def wai_today(use_case: GetWaiTodayUseCase = Depends(get_today_use_case)):
    """Today's published WAI with provenance, checks, and a raw-source cross-check."""
    result = use_case.execute()
    if result is None:
        raise HTTPException(status_code=404, detail="No weekly WAI indicators found")
    return result


@router.get("/wai/thresholds", response_model=WaiThresholdsResponse)
def wai_thresholds(use_case: GetWaiThresholdsUseCase = Depends(get_thresholds_use_case)):
    """Published WAI severity bands, sourced from the database with safe defaults."""
    return use_case.execute()


@router.get("/wai/validation", response_model=WaiValidationResponse)
def wai_validation(use_case: GetWaiValidationUseCase = Depends(get_validation_use_case)):
    """Rolling forecast accuracy for WAI predictions against complete observed weeks."""
    return use_case.execute()
