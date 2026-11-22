from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import threading


class EdgeEventRecorder:
    """
    将边缘事件追加保存为JSONL。

    一个文件只能属于一个run。每条记录使用连续递增的
    edge_seq，程序重新启动后会从已有最大序号继续。
    """

    def __init__(
        self,
        path,
        run_id,
    ):
        self.path = Path(path)
        self.run_id = str(run_id).strip()

        if not self.run_id:
            raise ValueError(
                "run_id must not be empty"
            )

        self.path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        self._lock = threading.Lock()
        self._last_sequence = (
            self._read_existing_sequence()
        )

    def _read_existing_sequence(self):
        """
        检查已有文件，并返回当前最大的edge_seq。
        """
        if not self.path.exists():
            return 0

        maximum_sequence = 0

        with self.path.open(
            "r",
            encoding="utf-8",
        ) as file:
            for line_number, raw_line in enumerate(
                file,
                start=1,
            ):
                line = raw_line.strip()

                if not line:
                    continue

                try:
                    record = json.loads(line)
                except json.JSONDecodeError as error:
                    raise ValueError(
                        "Invalid JSON in event log "
                        f"at line {line_number}"
                    ) from error

                existing_run_id = str(
                    record.get("run_id", "")
                )

                if existing_run_id != self.run_id:
                    raise ValueError(
                        "Existing event log run_id "
                        f"{existing_run_id!r} does not "
                        f"match {self.run_id!r}"
                    )

                try:
                    edge_sequence = int(
                        record["edge_seq"]
                    )
                except (
                    KeyError,
                    TypeError,
                    ValueError,
                ) as error:
                    raise ValueError(
                        "Invalid edge_seq in event log "
                        f"at line {line_number}"
                    ) from error

                if edge_sequence <= 0:
                    raise ValueError(
                        "edge_seq must be positive "
                        f"at line {line_number}"
                    )

                maximum_sequence = max(
                    maximum_sequence,
                    edge_sequence,
                )

        return maximum_sequence

    @staticmethod
    def _current_wall_time_utc():
        """
        返回ISO 8601格式的UTC墙钟时间。
        """
        return (
            datetime.now(timezone.utc)
            .isoformat()
            .replace("+00:00", "Z")
        )

    def append(
        self,
        event_type,
        data,
        sim_time=None,
        wall_time_utc=None,
    ):
        """
        追加一条事件并返回写入的记录。
        """
        event_type = str(event_type).strip()

        if not event_type:
            raise ValueError(
                "event_type must not be empty"
            )

        if data is None:
            data = {}

        if not isinstance(data, dict):
            raise ValueError(
                "data must be a dictionary"
            )

        if wall_time_utc is None:
            wall_time_utc = (
                self._current_wall_time_utc()
            )
        else:
            wall_time_utc = str(
                wall_time_utc
            )

        if sim_time is not None:
            sim_time = str(sim_time)

        with self._lock:
            next_sequence = (
                self._last_sequence + 1
            )

            record = {
                "schema_version": 1,
                "run_id": self.run_id,
                "edge_seq": next_sequence,
                "wall_time_utc": wall_time_utc,
                "sim_time": sim_time,
                "event_type": event_type,
                "data": deepcopy(data),
            }

            serialized = json.dumps(
                record,
                ensure_ascii=False,
                separators=(",", ":"),
            )

            with self.path.open(
                "a",
                encoding="utf-8",
                newline="\n",
            ) as file:
                file.write(serialized)
                file.write("\n")
                file.flush()
                os.fsync(file.fileno())

            self._last_sequence = (
                next_sequence
            )

        return deepcopy(record)

    def read_all(self):
        """
        读取当前文件中的所有有效记录。
        """
        if not self.path.exists():
            return []

        records = []

        with self.path.open(
            "r",
            encoding="utf-8",
        ) as file:
            for raw_line in file:
                line = raw_line.strip()

                if line:
                    records.append(
                        json.loads(line)
                    )

        return records

    @property
    def last_sequence(self):
        return self._last_sequence