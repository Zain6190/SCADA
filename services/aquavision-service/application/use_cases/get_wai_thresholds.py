from application.dtos import WaiThresholdsResponse
from domain.water_classifier import DEFAULT_THRESHOLDS
from infrastructure.db.repositories.wai_validation_repo import WaiValidationRepository


WAI_KEYS = (
    "wai_critical_min",
    "wai_severe_min",
    "wai_stressed_min",
    "wai_moderate_min",
)


class GetWaiThresholdsUseCase:
    def __init__(self, repo: WaiValidationRepository):
        self._repo = repo

    def execute(self) -> WaiThresholdsResponse:
        thresholds = dict(DEFAULT_THRESHOLDS)
        db_thresholds = self._repo.get_wai_thresholds()
        thresholds.update(db_thresholds)
        missing = [key for key in WAI_KEYS if key not in db_thresholds]
        if not db_thresholds:
            source = "defaults"
        elif missing:
            source = "database+defaults"
        else:
            source = "database"
        return WaiThresholdsResponse(
            wai_critical_min=thresholds["wai_critical_min"],
            wai_severe_min=thresholds["wai_severe_min"],
            wai_stressed_min=thresholds["wai_stressed_min"],
            wai_moderate_min=thresholds["wai_moderate_min"],
            source=source,
        )
