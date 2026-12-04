from django.urls import include, path
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from apps.api import views

router = DefaultRouter()
router.register("carriers", views.CarrierViewSet)
router.register("trucks", views.TruckViewSet)
router.register("drivers", views.DriverViewSet)
router.register("hos", views.HOSSnapshotViewSet)
router.register("shippers", views.ShipperViewSet)
router.register("lanes", views.LaneViewSet)
router.register("loads", views.LoadViewSet)
router.register("bids", views.BidViewSet)
router.register("assignments", views.AssignmentViewSet)
router.register("scoring-runs", views.ScoringRunViewSet)
router.register("optimizer-runs", views.OptimizerRunViewSet)
router.register("profiles", views.ScoringProfileViewSet)

urlpatterns = [
    path("auth/token/", TokenObtainPairView.as_view(), name="token_obtain_pair"),
    path("auth/token/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
    path("dispatch/optimize/", views.optimize, name="dispatch-optimize"),
    path("tasks/<str:task_id>/", views.task_status, name="task-status"),
    path("", include(router.urls)),
]
