from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from application.dtos import SurfaceWaterResponse
from application.use_cases.get_surface_water import GetSurfaceWaterUseCase
from infrastructure.db.engine import get_session
from infrastructure.db.repositories.surface_water_repo import SurfaceWaterRepository

router = APIRouter()


def get_use_case(session: Session = Depends(get_session)) -> GetSurfaceWaterUseCase:
    return GetSurfaceWaterUseCase(SurfaceWaterRepository(session))


@router.get("/surface-water", response_model=SurfaceWaterResponse)
def get_surface_water(use_case: GetSurfaceWaterUseCase = Depends(get_use_case)):
    return use_case.execute()
