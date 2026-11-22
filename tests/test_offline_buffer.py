"""B：断网补传缓冲的测试（第15章"恢复后按序补传历史记录"）。"""
import pytest

from src.edge.offline_buffer import OfflineBuffer


def test_drain_returns_records_in_edge_seq_order():
    buffer = OfflineBuffer()
    buffer.append({"event": "third"}, edge_seq=30)
    buffer.append({"event": "first"}, edge_seq=10)
    buffer.append({"event": "second"}, edge_seq=20)

    drained = buffer.drain()

    assert [record["event"] for record in drained] == ["first", "second", "third"]
    assert [record["edge_seq"] for record in drained] == [10, 20, 30]
    assert len(buffer) == 0


def test_drain_marks_replay_so_cloud_can_skip_scheduling():
    buffer = OfflineBuffer()
    buffer.append({"event": "offline_schedule", "plan": {"A": 6.0}}, edge_seq=7)

    drained = buffer.drain()

    assert drained[0]["replay"] is True
    assert drained[0]["replay_reason"] == "offline_backlog"
    # 原始载荷必须保留，不能因为标记而丢字段
    assert drained[0]["plan"] == {"A": 6.0}


def test_sequence_span_and_missing_sequences():
    buffer = OfflineBuffer()
    buffer.append({"event": "a"}, edge_seq=3)
    buffer.append({"event": "b"}, edge_seq=5)
    buffer.append({"event": "c"}, edge_seq=6)

    assert buffer.sequence_span == (3, 6)
    assert buffer.missing_sequences() == [4]

    buffer.append({"event": "d"}, edge_seq=4)
    assert buffer.missing_sequences() == []


def test_records_without_edge_seq_are_not_dropped():
    buffer = OfflineBuffer()
    buffer.append({"event": "unsequenced"})
    buffer.append({"event": "sequenced"}, edge_seq=1)

    drained = buffer.drain()

    assert [record["event"] for record in drained] == ["sequenced", "unsequenced"]
    assert "edge_seq" not in drained[1]


def test_append_rejects_bad_input():
    buffer = OfflineBuffer()

    with pytest.raises(ValueError):
        buffer.append("not a dict")
    for bad_seq in (0, -1, 1.5, True):
        with pytest.raises(ValueError):
            buffer.append({"event": "x"}, edge_seq=bad_seq)


def test_buffer_is_consumed_once():
    buffer = OfflineBuffer()
    buffer.append({"event": "a"}, edge_seq=1)

    first = buffer.drain()
    second = buffer.drain()

    assert len(first) == 1
    assert second == []


def test_stored_payload_is_a_copy():
    buffer = OfflineBuffer()
    payload = {"event": "a", "plan": {"A": 6.0}}
    buffer.append(payload, edge_seq=1)

    payload["plan"]["A"] = 0.0
    drained = buffer.drain()

    assert drained[0]["plan"] == {"A": 6.0}


def test_mark_replayed_does_not_mutate_input():
    original = [{"event": "x", "edge_seq": 2}]
    marked = OfflineBuffer.mark_replayed(original)

    assert "replay" not in original[0]
    assert marked[0]["replay"] is True
