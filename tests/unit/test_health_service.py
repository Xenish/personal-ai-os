from personal_ai_os.application.services.health import HealthService


def test_health_service_returns_ok_status() -> None:
    service = HealthService()

    response = service.get_health_status()

    assert response == "ok"
