# presentation/http/routers/overview.py
# GET /water/overview  - national KPI summary.
# GET /water/freshness - how old each source's data really is.
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from application.dtos import FreshnessResponse, WaterOverviewResponse
from application.use_cases.get_freshness import GetFreshnessUseCase
from application.use_cases.get_water_overview import GetWaterOverviewUseCase
from infrastructure.db.engine import get_session
from infrastructure.db.repositories.water_alert_repo import WaterAlertRepository
from infrastructure.db.repositories.water_indicator_repo import WaterIndicatorRepository

router = APIRouter()


def get_use_case(session: Session = Depends(get_session)) -> GetWaterOverviewUseCase:
    return GetWaterOverviewUseCase(
        WaterIndicatorRepository(session), WaterAlertRepository(session)
    )


@router.get("/overview", response_model=WaterOverviewResponse)
def get_overview(use_case: GetWaterOverviewUseCase = Depends(get_use_case)):
    """Aggregate the latest week's indicators into national KPIs."""
    return use_case.execute()


@router.get("/freshness", response_model=FreshnessResponse)
def get_freshness(session: Session = Depends(get_session)):
    """Honest age of every source, by its own bulletin date or satellite month."""
    return GetFreshnessUseCase(session).execute()
