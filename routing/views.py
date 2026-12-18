import json

from django.http import JsonResponse
from django.shortcuts import render
from django.utils.http import urlencode
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods

from .services.errors import PlannerError
from .services.planner import plan_trip
from .services.station_index import get_index


def _params(request):
    if request.method == "POST":
        try:
            body = json.loads(request.body or b"{}")
        except json.JSONDecodeError:
            raise PlannerError("Request body must be JSON.")
        if not isinstance(body, dict):
            raise PlannerError("Request body must be a JSON object.")
        return body
    return request.GET


def _plan(request):
    p = _params(request)
    return plan_trip(
        str(p.get("start", "")),
        str(p.get("finish", "")),
        start_fuel=p.get("start_fuel"),
        corridor_miles=p.get("corridor_miles"),
        stop_penalty=p.get("stop_penalty"),
    )


@csrf_exempt
@require_http_methods(["GET", "POST"])
def route_plan(request):
    """GET /api/route/?start=...&finish=...  or  POST {"start": ..., "finish": ...}"""
    try:
        result = _plan(request)
    except PlannerError as exc:
        return JsonResponse({"error": exc.message}, status=exc.status)
    a = result["assumptions"]
    q = urlencode({"start": result["start"]["query"], "finish": result["finish"]["query"],
                   "start_fuel": a["start_fuel_fraction"], "corridor_miles": a["corridor_miles"],
                   "stop_penalty": a["stop_penalty_dollars"]})
    result["map_url"] = request.build_absolute_uri(f"/api/route/map/?{q}")
    return JsonResponse(result)


@require_GET
def route_map(request):
    """Same plan, drawn on a Leaflet map (served from cache: no extra API calls)."""
    try:
        result = _plan(request)
    except PlannerError as exc:
        return render(request, "routing/map.html", {"error": exc.message}, status=exc.status)
    return render(request, "routing/map.html", {"result": result})


@require_GET
def health(request):
    return JsonResponse({"status": "ok", "stations_loaded": len(get_index())})
