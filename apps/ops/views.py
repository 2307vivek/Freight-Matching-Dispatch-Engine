from django.db import connection
from django.http import JsonResponse
from django.views.decorators.http import require_GET


@require_GET
def healthz(request):
    """Liveness probe: process is up."""
    return JsonResponse({"status": "ok"})


@require_GET
def readyz(request):
    """Readiness probe: checks database and cache connectivity."""
    checks: dict[str, str] = {}
    healthy = True

    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        checks["database"] = "ok"
    except Exception as exc:  # pragma: no cover - defensive
        checks["database"] = f"error: {exc}"
        healthy = False

    try:
        from django.core.cache import cache

        cache.set("readyz", "1", timeout=5)
        if cache.get("readyz") != "1":
            raise RuntimeError("cache round-trip failed")
        checks["cache"] = "ok"
    except Exception as exc:  # pragma: no cover - defensive
        checks["cache"] = f"error: {exc}"
        healthy = False

    status = 200 if healthy else 503
    payload = {"status": "ok" if healthy else "degraded", "checks": checks}
    return JsonResponse(payload, status=status)
