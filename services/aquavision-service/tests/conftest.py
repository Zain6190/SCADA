import pytest


@pytest.fixture(autouse=True)
def _clear_forecast_cache():
    try:
        from infrastructure import forecast_cache

        forecast_cache.clear()
    except Exception:
        pass
    yield
