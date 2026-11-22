"""B：断网期间的待补传缓冲（第15章"恢复时按序补传历史记录"）。

第15章要求：

> edge 始终把遥测、回执和模式事件追加到本地 JSONL，按 run_id 和 edge_seq 编号；
> 断云期间继续写入。恢复时**先同步当前状态供新调度，再按序补传历史记录**，
> cloud 幂等入库并确认连续序号。**历史补传只用于审计，不触发过去的调度**。

所以补传必须满足三点，本模块负责后两点（第一点由 `EdgeEventRecorder` 落盘保证）：

1. 严格按 `edge_seq` 升序补传，让云端能核对"序号连续"；
2. 补传记录带 ``replay: true`` 与 ``replay_reason``，云端据此判断"这是审计回放，
   不是新的调度输入"，绝不因为补传而重跑过去的计划；
3. 缺号要能被发现。``missing_sequences()`` 直接给出缺口，便于核对。

本模块是纯逻辑，不依赖 MQTT，所以离线也能单测。
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Iterable


class OfflineBuffer:
    """按写入顺序保存待补传记录，drain 时按 edge_seq 升序交出并清空。"""

    def __init__(self) -> None:
        self._items: list[tuple[int | None, dict[str, Any]]] = []

    def __len__(self) -> int:
        return len(self._items)

    def __bool__(self) -> bool:
        return bool(self._items)

    def append(self, payload: dict[str, Any], *, edge_seq: int | None = None) -> None:
        if not isinstance(payload, dict):
            raise ValueError("待补传记录必须是字典")
        if edge_seq is not None:
            if type(edge_seq) is not int or edge_seq <= 0:
                raise ValueError("edge_seq 必须是正整数")
        self._items.append((edge_seq, deepcopy(payload)))

    @property
    def sequence_span(self) -> tuple[int | None, int | None]:
        """补传区间（最小/最大 edge_seq），供恢复时的同步消息声明。"""
        numbers = [seq for seq, _ in self._items if seq is not None]
        if not numbers:
            return (None, None)
        return (min(numbers), max(numbers))

    def missing_sequences(self) -> list[int]:
        """缺口列表；空表示序号连续。云端可用它确认没有丢记录。"""
        numbers = sorted(seq for seq, _ in self._items if seq is not None)
        if not numbers:
            return []
        present = set(numbers)
        return [seq for seq in range(numbers[0], numbers[-1] + 1) if seq not in present]

    def drain(self, *, reason: str = "offline_backlog") -> list[dict[str, Any]]:
        """按 edge_seq 升序返回补传记录（带 replay 标记），并清空缓冲。

        没有 edge_seq 的记录排在最后，保持写入顺序，不会被静默丢弃。
        """
        ordered = sorted(
            self._items,
            key=lambda item: (item[0] is None, item[0] if item[0] is not None else 0),
        )
        records = []
        for edge_seq, payload in ordered:
            record = deepcopy(payload)
            record["replay"] = True
            record["replay_reason"] = reason
            if edge_seq is not None:
                record["edge_seq"] = edge_seq
            records.append(record)
        self._items.clear()
        return records

    def peek(self) -> list[dict[str, Any]]:
        """不消费地看一眼（调试/日志用）。"""
        return [deepcopy(payload) for _, payload in self._items]

    @staticmethod
    def mark_replayed(records: Iterable[dict[str, Any]],
                      *, reason: str = "offline_backlog") -> list[dict[str, Any]]:
        """给一批已有记录加补传标记，不修改入参。"""
        marked = []
        for record in records:
            item = deepcopy(record)
            item["replay"] = True
            item["replay_reason"] = reason
            marked.append(item)
        return marked
