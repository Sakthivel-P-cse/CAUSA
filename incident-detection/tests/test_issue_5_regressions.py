from datetime import datetime, timezone
from unittest.mock import Mock

from classify.confusion import ConfusionMatrix
from contracts import FaultClass
from ingest.clients.loki_client import LokiClient
from ingest.clients.prometheus_client import PrometheusClient
from remediation.plan_schema import TypedPlanSpec
from scoring.fitted_weights import _parse_calibration_mapping


def test_historical_instant_queries_use_window_end():
    client = PrometheusClient('http://localhost')
    client._instant_safe = Mock(return_value=[])
    at = datetime(2020, 1, 1, tzinfo=timezone.utc)
    client.get_service_edges(at=at)
    client.get_infra_nodes(at=at)
    assert all(call.kwargs.get('at') == at for call in client._instant_safe.call_args_list)


def test_missing_restart_is_unknown_and_zero_is_preserved():
    client = PrometheusClient('http://localhost')
    def query(q, **kwargs):
        if 'phase=' in q:
            return [{'metric': {'namespace': 'ns', 'pod': 'p'}, 'value': [0, '1']}]
        if 'restarts' in q and query.observed:
            return [{'metric': {'namespace': 'ns', 'pod': 'p'}, 'value': [0, '0']}]
        return []
    query.observed = False
    client._instant_safe = query
    assert client.get_infra_nodes()[0].restart_count is None
    query.observed = True
    assert client.get_infra_nodes()[0].restart_count == 0


def test_empty_node_map_retries():
    client = PrometheusClient('http://localhost')
    client._instant_safe = Mock(side_effect=[[], [{'metric': {'node': 'n', 'internal_ip': '1.2.3.4'}}]])
    assert client._node_ip_maps() == ({}, {})
    assert client._node_ip_maps()[1] == {'n': '1.2.3.4'}


def test_custom_loki_label(monkeypatch):
    monkeypatch.setenv('CAUSA_SERVICE_NAME_LABEL_KEYS', 'team_service')
    assert LokiClient._service_from_labels({'team_service': 'checkout'}) == 'checkout'


def test_confusion_matrix_subset_serializes():
    assert ConfusionMatrix(labels=[FaultClass.APP_LOGIC]).to_dict()['hard_confusions'] == []


def test_calibration_rejects_out_of_range_and_decreasing():
    assert _parse_calibration_mapping({'calibration': {'mapping': [[i / 10, 1.4] for i in range(9)] + [[.9, -.5]]}}) is None
    assert _parse_calibration_mapping({'calibration': {'mapping': [[i / 10, (9-i) / 10] for i in range(10)]}}) is None
    assert _parse_calibration_mapping({'calibration': {'mapping': [[i / 10, i / 10] for i in range(10)]}}) is not None


def test_invalid_expiry_is_expired():
    spec = TypedPlanSpec.from_dict({'expires_at': 'invalid', 'target': {'name': 'n'}, 'change': {'patch': {'x': 1}, 'inverse': {'x': 0}}})
    assert spec.is_expired()


def test_custom_low_threshold_is_used_for_role(monkeypatch):
    from contracts import NodeKind, Thresholds
    from graphs.influence_graph import InfluenceGraph
    from graphs.types import Node
    from rca.types import KernelAnomaly
    from scoring import signals
    graph = InfluenceGraph(nodes={'n': Node('n', NodeKind.SERVICE, 'n')}, edges=[])
    anomaly = KernelAnomaly(anomaly_score={'n': .3}, first_deviation_time={'n': 1}, resource_deviation={}, thresholds=Thresholds(theta_low=.4))
    seen = []
    original = signals.derive_role
    def capture(*args, **kwargs):
        seen.append(kwargs.get('theta_low'))
        return original(*args, **kwargs)
    monkeypatch.setattr(signals, 'derive_role', capture)
    signals.compute_signals(graph, anomaly)
    assert seen == [.4]


def test_rollback_plan_uses_kubectl_context(monkeypatch):
    from contracts import NodeKind, Role, RootCauseCandidate, SignalScores
    from remediation.apply import k8s
    from remediation.branches.dependency import propose_rollback
    monkeypatch.delenv('CONTEXT', raising=False)
    monkeypatch.setenv('KUBECTL_CONTEXT', 'other-cluster')
    monkeypatch.setattr(k8s, 'read_workload_revision', lambda *a: {'kind': 'Deployment', 'revision': '1', 'images': {}})
    candidate = RootCauseCandidate(node_id='svc', node_kind=NodeKind.SERVICE, score=.9, confidence=.9, role=Role.ORIGIN, signals=SignalScores(T=0, D=0, P=0), dev_vector={}, explanation='')
    assert propose_rollback(candidate)['plan_spec']['target']['cluster'] == 'other-cluster'
