"""REST endpoints for the dispatch engine."""

from __future__ import annotations

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.permissions import IsAuthenticated, IsAuthenticatedOrReadOnly
from rest_framework.request import Request
from rest_framework.response import Response

from apps.dispatch import services
from apps.dispatch.models import (
    Assignment,
    Bid,
    OptimizerRun,
    ScoringProfile,
    ScoringRun,
)
from apps.dispatch.services import DispatchError
from apps.fleet.models import Carrier, Driver, HOSSnapshot, Truck
from apps.freight.models import Lane, Load, Shipper

from . import serializers


def _error(exc: DispatchError) -> Response:
    return Response(
        {"error": exc.code, "detail": exc.message},
        status=exc.status_code,
    )


class CarrierViewSet(viewsets.ModelViewSet):
    queryset = Carrier.objects.all()
    serializer_class = serializers.CarrierSerializer
    filterset_fields = ["active"]
    search_fields = ["name", "mc_number"]
    ordering_fields = ["name", "rating", "created_at"]


class TruckViewSet(viewsets.ModelViewSet):
    queryset = Truck.objects.select_related("carrier", "driver")
    serializer_class = serializers.TruckSerializer
    filterset_fields = ["carrier", "equipment_type", "hazmat_capable"]


class DriverViewSet(viewsets.ModelViewSet):
    queryset = Driver.objects.select_related("carrier", "truck")
    serializer_class = serializers.DriverSerializer
    filterset_fields = ["carrier", "status", "home_state", "hazmat_endorsed"]
    search_fields = ["name", "email", "home_city"]
    ordering_fields = ["name", "created_at"]

    @extend_schema(
        parameters=[OpenApiParameter("k", int, default=10, description="Number of loads")],
        responses={200: OpenApiTypes.OBJECT},
        description="Rank feasible loads for this driver with feature explanations.",
    )
    @action(detail=True, methods=["get"])
    def recommendations(self, request: Request, pk: str | None = None) -> Response:
        try:
            payload = services.recommend_loads(
                int(pk),
                k=int(request.query_params.get("k", 10)),
                use_cache=request.query_params.get("cache", "1") != "0",
            )
        except DispatchError as exc:
            return _error(exc)
        except (TypeError, ValueError):
            return Response({"detail": "k must be an integer"}, status=400)
        return Response(payload)


class HOSSnapshotViewSet(viewsets.ModelViewSet):
    queryset = HOSSnapshot.objects.select_related("driver")
    serializer_class = serializers.HOSSnapshotSerializer
    filterset_fields = ["driver"]


class ShipperViewSet(viewsets.ModelViewSet):
    queryset = Shipper.objects.all()
    serializer_class = serializers.ShipperSerializer
    search_fields = ["name"]


class LaneViewSet(viewsets.ModelViewSet):
    queryset = Lane.objects.all()
    serializer_class = serializers.LaneSerializer
    filterset_fields = ["origin_state", "dest_state"]


class LoadViewSet(viewsets.ModelViewSet):
    queryset = Load.objects.select_related("shipper")
    serializer_class = serializers.LoadSerializer
    filterset_fields = ["status", "equipment_required", "hazmat", "origin_state", "dest_state"]
    search_fields = ["reference", "origin_city", "dest_city"]
    ordering_fields = ["pickup_window_start", "rate_usd", "distance_miles", "created_at"]

    @extend_schema(
        parameters=[OpenApiParameter("driver", int, required=True)],
        responses={200: OpenApiTypes.OBJECT},
        description="Explain how a single driver/load pair scores.",
    )
    @action(detail=True, methods=["get"], url_path="score-breakdown")
    def score_breakdown(self, request: Request, pk: str | None = None) -> Response:
        driver = request.query_params.get("driver")
        if not driver:
            return Response({"detail": "driver query parameter is required"}, status=400)
        try:
            payload = services.score_breakdown(int(driver), int(pk))
        except DispatchError as exc:
            return _error(exc)
        return Response(payload)


class BidViewSet(viewsets.ModelViewSet):
    queryset = Bid.objects.select_related("load", "carrier")
    serializer_class = serializers.BidSerializer
    filterset_fields = ["load", "carrier", "status"]


class AssignmentViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    queryset = Assignment.objects.select_related("load", "driver", "carrier")
    permission_classes = [IsAuthenticatedOrReadOnly]
    filterset_fields = ["status", "driver", "carrier", "load"]
    ordering_fields = ["assigned_at", "score"]

    def get_serializer_class(self):
        if self.action == "create":
            return serializers.AssignmentCreateSerializer
        return serializers.AssignmentSerializer

    def create(self, request: Request, *args, **kwargs) -> Response:
        serializer = serializers.AssignmentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        idempotency_key = (
            request.headers.get("Idempotency-Key") or data.get("idempotency_key") or None
        )
        try:
            assignment = services.assign_load(
                load_id=data["load"].id,
                driver_id=data["driver"].id,
                idempotency_key=idempotency_key,
            )
        except DispatchError as exc:
            return _error(exc)
        return Response(
            serializers.AssignmentSerializer(assignment).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["post"], permission_classes=[IsAuthenticated])
    def cancel(self, request: Request, pk: str | None = None) -> Response:
        try:
            assignment = services.cancel_assignment(int(pk))
        except DispatchError as exc:
            return _error(exc)
        return Response(serializers.AssignmentSerializer(assignment).data)


class ScoringRunViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = ScoringRun.objects.select_related("driver", "load")
    serializer_class = serializers.ScoringRunSerializer
    filterset_fields = ["driver", "load", "profile_version"]


class OptimizerRunViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = OptimizerRun.objects.all()
    serializer_class = serializers.OptimizerRunSerializer


class ScoringProfileViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = ScoringProfile.objects.all()
    serializer_class = serializers.ScoringProfileSerializer
    filterset_fields = ["active", "name"]


@extend_schema(
    request=OpenApiTypes.OBJECT,
    responses={200: OpenApiTypes.OBJECT, 202: OpenApiTypes.OBJECT},
    description=(
        "Solve a batch assignment. Pass `async: true` to enqueue it on Celery. "
        "Only posted loads and available drivers are candidates."
    ),
)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def optimize(request: Request) -> Response:
    driver_ids = request.data.get("driver_ids")
    load_ids = request.data.get("load_ids")
    run_async = bool(request.data.get("async", False))

    if driver_ids is not None and not isinstance(driver_ids, list):
        return Response({"detail": "driver_ids must be a list"}, status=400)
    if load_ids is not None and not isinstance(load_ids, list):
        return Response({"detail": "load_ids must be a list"}, status=400)

    if run_async:
        from apps.dispatch.tasks import run_optimization

        task = run_optimization.delay(driver_ids=driver_ids, load_ids=load_ids)
        return Response({"task_id": task.id, "state": "queued"}, status=status.HTTP_202_ACCEPTED)

    try:
        payload = services.optimize_assignments(driver_ids=driver_ids, load_ids=load_ids)
    except DispatchError as exc:
        return _error(exc)
    return Response(payload)


@extend_schema(responses={200: OpenApiTypes.OBJECT})
@api_view(["GET"])
def task_status(request: Request, task_id: str) -> Response:
    from config.celery import app

    result = app.AsyncResult(task_id)
    payload = {"task_id": task_id, "state": result.state}
    if result.successful():
        payload["result"] = result.result
    elif result.failed():
        payload["error"] = str(result.result)
    return Response(payload)
