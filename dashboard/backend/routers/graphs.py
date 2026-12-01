from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query

from dashboard.backend.dependencies import get_prometheus, get_store, get_tempo
from dashboard.backend.db import DashboardStore
from dashboard.backend.errors import api_error, check_time_range, raise_upstream_error

router = APIRouter()


def _edge_to_dict(e: Any) -> dict[str, Any]:
    return {
        "source": getattr(e, "caller", None) or getattr(e, "source", None),
        "target": getattr(e, "callee", None) or getattr(e, "target", None),
        "request_rate": float(getattr(e, "request_rate", 0) or 0),
        "error_rate": float(getattr(e, "error_rate", 0) or 0),
        "latency_p99_ms": float(getattr(e, "latency_p99_ms", 0) or 0),
    }


@router.get("/service-dependency")
def service_dependency(
    service: str | None = Query(None),
    minutes: int = Query(5, ge=1, le=1440),
    start: datetime | None = Query(None),
    end: datetime | None = Query(None),
    prom=Depends(get_prometheus),
) -> dict[str, Any]:
    if (start is None) != (end is None):
        raise api_error(422, "invalid_time_range", "Start and end must be supplied together")
    check_time_range(start, end)
    window, at = f"{minutes}m", None
    if start is not None and end is not None:
        window, at = f"{max(60, int((end - start).total_seconds()))}s", end
    try:
        prom.check_available()
        edges = [_edge_to_dict(e) for e in prom.get_service_edges(window=window, at=at)]
        if service:
            edges = [
                edge for edge in edges
                if service in {edge.get("source"), edge.get("target")}
            ]
    except Exception as exc:
        raise_upstream_error("prometheus", "service dependency", exc)
    nodes: dict[str, dict[str, Any]] = {}
    for e in edges:
        for key in ("source", "target"):
            name = e.get(key)
            if name and name not in nodes:
                nodes[name] = {"id": name, "label": name, "kind": "service", "status": "ok"}
        if e.get("error_rate", 0) > 0.05 and e.get("target") in nodes:
            nodes[e["target"]]["status"] = "error"
    return {
        "nodes": list(nodes.values()),
        "edges": [
            {
                "id": f"{e['source']}->{e['target']}",
                "source": e["source"],
                "target": e["target"],
                "label": f"{e['request_rate']:.1f} r/s",
                "error_rate": e["error_rate"],
                "animated": e["error_rate"] >= 0.05,
            }
            for e in edges
            if e.get("source") and e.get("target")
        ],
    }


@router.get("/infrastructure")
def infrastructure(
    service: str | None = Query(None),
    prom=Depends(get_prometheus),
) -> dict[str, Any]:
    try:
        infra = prom.get_infra_nodes()
    except Exception as exc:
        raise_upstream_error("prometheus", "infrastructure", exc)
    nodes = []
    for n in infra:
        name = getattr(n, "name", None) or getattr(n, "node", None) or str(n)
        if service and service.lower() not in name.lower():
            continue
        kind = getattr(n, "kind", None) or "node"
        cpu = float(getattr(n, "cpu_usage_pct", 0) or 0)
        status = "error" if cpu > 90 else "warn" if cpu > 70 else "ok"
        nodes.append(
            {
                "id": name,
                "label": name,
                "kind": kind,
                "status": status,
                "cpu_pct": cpu,
                "memory_pct": float(getattr(n, "memory_usage_pct", 0) or 0),
                "condition": getattr(n, "condition", None),
                "namespace": getattr(n, "namespace", None),
            }
        )
    return {"nodes": nodes, "edges": []}


@router.get("/trace-execution")
def trace_execution(
    trace_id: str = Query(...),
    tempo=Depends(get_tempo),
) -> dict[str, Any]:
    try:
        spans = tempo.get_trace(trace_id)
    except ValueError as exc:
        raise api_error(422, "invalid_trace_id", str(exc)) from exc
    except Exception as exc:
        raise_upstream_error("tempo", "trace graph", exc, not_found=True)
    nodes = []
    edges = []
    for s in spans:
        nodes.append(
            {
                "id": s.span_id,
                "label": f"{s.service}:{s.operation}",
                "kind": "span",
                "status": "error" if s.status_code == 2 else "ok",
                "service": s.service,
                "duration_ms": s.duration_ms,
            }
        )
        if s.parent_span_id:
            edges.append(
                {
                    "id": f"{s.parent_span_id}->{s.span_id}",
                    "source": s.parent_span_id,
                    "target": s.span_id,
                    "animated": s.status_code == 2,
                }
            )
    return {"nodes": nodes, "edges": edges}


@router.get("/incident")
def incident_graph(
    report_id: str = Query(...),
    store: DashboardStore = Depends(get_store),
) -> dict[str, Any]:
    item = store.get_report(report_id)
    if not item:
        raise api_error(404, "not_found", "Report not found")
    nodes: dict[str, dict[str, Any]] = {}
    edges = []
    origin = item.get("root_cause_service")
    for cand in item.get("origin_candidates") or []:
        nid = cand.get("node_id")
        if not nid:
            continue
        role = cand.get("role") or "candidate"
        status = "origin" if role == "origin" else "amplifier" if role == "amplifier" else "ok"
        nodes[nid] = {
            "id": nid,
            "label": nid,
            "kind": cand.get("node_kind") or "service",
            "status": status,
            "role": role,
            "score": cand.get("score"),
        }
        if origin and nid != origin:
            edges.append(
                {
                    "id": f"{origin}->{nid}",
                    "source": origin,
                    "target": nid,
                    "animated": role == "amplifier",
                }
            )
    for nid in item.get("blast_radius") or []:
        if nid not in nodes:
            nodes[nid] = {"id": nid, "label": nid, "kind": "service", "status": "blast"}
        if origin and nid != origin:
            edges.append(
                {
                    "id": f"{origin}-blast-{nid}",
                    "source": origin,
                    "target": nid,
                    "style": "dashed",
                }
            )
    if origin and origin not in nodes:
        nodes[origin] = {
            "id": origin,
            "label": origin,
            "kind": "service",
            "status": "origin",
            "role": "origin",
        }
    return {"nodes": list(nodes.values()), "edges": edges, "origin": origin}
