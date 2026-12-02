"""Four-graph construction from C1 topology + traces."""

from __future__ import annotations

from dataclasses import dataclass, field

from contracts import CallType

from .types import Edge, Node, Span


def derive_call_type(span: Span, parent: Span | None = None) -> CallType:
    """Derive call_type from span kind / attributes at construction time."""
    kind = (span.span_kind or "").upper()
    attrs = span.attributes or {}

    if attrs.get("runs_on") or attrs.get("infra.runs_on"):
        return CallType.RUNS_ON

    messaging = attrs.get("messaging.system") or attrs.get("messaging.destination")
    if messaging or kind in {"PRODUCER", "CONSUMER"}:
        return CallType.ASYNC

    return CallType.SYNC


@dataclass
class Graph:
    """Simple directed graph used by the four graph builders."""

    nodes: dict[str, Node] = field(default_factory=dict)
    edges: list[Edge] = field(default_factory=list)

    def add_node(self, node: Node) -> None:
        self.nodes[node.node_id] = node

    def add_edge(self, edge: Edge) -> None:
        self.edges.append(edge)

    def successors(self, node_id: str) -> list[str]:
        return [e.dst for e in self.edges if e.src == node_id]

    def predecessors(self, node_id: str) -> list[str]:
        return [e.src for e in self.edges if e.dst == node_id]

    def out_edges(self, node_id: str) -> list[Edge]:
        return [e for e in self.edges if e.src == node_id]

    def in_edges(self, node_id: str) -> list[Edge]:
        return [e for e in self.edges if e.dst == node_id]


