from datetime import datetime, timezone

from application.dtos import DemoSummaryResponse
from infrastructure.db.repositories.demo_summary_repo import DemoSummaryRepository


class GetDemoSummaryUseCase:
    def __init__(self, repo: DemoSummaryRepository):
        self._repo = repo

    def execute(self) -> DemoSummaryResponse:
        summary = self._repo.get_summary()
        return DemoSummaryResponse(
            generated_at=datetime.now(timezone.utc),
            regions_monitored=summary["regions_current"],
            active_assets=summary["active_assets"],
            model_versions=summary["model_versions"],
            weekly_rows=summary["weekly_rows"],
            weeks_covered=summary["weeks_covered"],
            latest_week=summary["latest_week"],
            regions_current=summary["regions_current"],
            punjab_change_pct=summary["punjab_change_pct"],
            sindh_change_pct=summary["sindh_change_pct"],
            scored_predictions=summary["scored_predictions"],
            forecast_period_start=summary["forecast_period_start"],
            forecast_period_end=summary["forecast_period_end"],
            live_forecast_rows=summary["live_forecast_rows"],
            validation_reports=summary["validation_reports"],
            models_in_production=summary["models_in_production"],
            models_in_shadow=summary["models_in_shadow"],
            latest_production_signed=summary["latest_production_signed"],
            alerts_open=summary["alerts_open"],
            alerts_escalated=summary["alerts_escalated"],
            alerts_new=summary["alerts_new"],
            alerts_resolved=summary["alerts_resolved"],
            alerts_total=summary["alerts_total"],
            roles=summary["roles"],
            irsa_runs_success=summary["irsa_runs_success"],
            ml_runs_success=summary["ml_runs_success"],
            surface_water_rows=summary["surface_water_rows"],
        )
