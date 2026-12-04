from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from apps.fleet.models import EquipmentType
from tests.factories import (
    CarrierFactory,
    DriverFactory,
    HOSSnapshotFactory,
    LoadFactory,
    ShipperFactory,
    TruckFactory,
)


@pytest.fixture
def api_client() -> APIClient:
    return APIClient()


@pytest.fixture
def auth_client(db) -> APIClient:
    user = get_user_model().objects.create_user(
        email="api@example.com", password="test-pass-123"
    )
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def driver_with_truck(db):
    carrier = CarrierFactory()
    driver = DriverFactory(carrier=carrier)
    TruckFactory(carrier=carrier, driver=driver, equipment_type=EquipmentType.DRY_VAN)
    HOSSnapshotFactory(driver=driver, available_at=timezone.now())
    return driver


@pytest.fixture
def load(db):
    shipper = ShipperFactory()
    return LoadFactory(shipper=shipper)


def test_recommendations_are_public(api_client, driver_with_truck, load):
    response = api_client.get(f"/api/v1/drivers/{driver_with_truck.id}/recommendations/?k=3")
    assert response.status_code == 200
    assert response.data["driver"] == driver_with_truck.id
    assert response.data["results"][0]["load"] == load.id
    assert "contributions" in response.data["results"][0]


def test_optimize_requires_authentication(api_client, driver_with_truck):
    response = api_client.post("/api/v1/dispatch/optimize/", {"driver_ids": []}, format="json")
    assert response.status_code in (401, 403)


def test_optimize_with_authentication(auth_client, driver_with_truck, load):
    response = auth_client.post(
        "/api/v1/dispatch/optimize/",
        {"driver_ids": [driver_with_truck.id]},
        format="json",
    )
    assert response.status_code == 200
    assert response.data["optimal"]["assigned_count"] == 1


def test_assignment_endpoint(auth_client, driver_with_truck, load):
    response = auth_client.post(
        "/api/v1/assignments/",
        {"load": load.id, "driver": driver_with_truck.id},
        format="json",
        HTTP_IDEMPOTENCY_KEY="api-req-1",
    )
    assert response.status_code == 201
    assert response.data["status"] == "active"


def test_assignment_endpoint_enforces_idempotency(auth_client, driver_with_truck, load):
    payload = {"load": load.id, "driver": driver_with_truck.id}
    first = auth_client.post(
        "/api/v1/assignments/", payload, format="json", HTTP_IDEMPOTENCY_KEY="same-key"
    )
    second = auth_client.post(
        "/api/v1/assignments/", payload, format="json", HTTP_IDEMPOTENCY_KEY="same-key"
    )
    assert first.status_code == 201
    assert second.status_code == 201
    assert first.data["id"] == second.data["id"]


def test_score_breakdown_endpoint(api_client, driver_with_truck, load):
    response = api_client.get(
        f"/api/v1/loads/{load.id}/score-breakdown/?driver={driver_with_truck.id}"
    )
    assert response.status_code == 200
    assert response.data["feasible"] is True
    assert response.data["load"] == load.id


def test_openapi_schema_is_served(api_client):
    response = api_client.get("/api/schema/")
    assert response.status_code == 200


def test_health_endpoints(api_client, db):
    assert api_client.get("/healthz").status_code == 200
    assert api_client.get("/readyz").status_code == 200
