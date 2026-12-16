from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from application.dtos import DemoSummaryResponse
from application.use_cases.get_demo_summary import GetDemoSummaryUseCase
from infrastructure.db.engine import get_session
from infrastructure.db.repositories.demo_summary_repo import DemoSummaryRepository

router = APIRouter()


def get_demo_summary_use_case(session: Session = Depends(get_session)) -> GetDemoSummaryUseCase:
    return GetDemoSummaryUseCase(DemoSummaryRepository(session))


@router.get("/demo/summary", response_model=DemoSummaryResponse)
def demo_summary(use_case: GetDemoSummaryUseCase = Depends(get_demo_summary_use_case)):
    """Read-only counts used by the generated defense deck."""
    return use_case.execute()
