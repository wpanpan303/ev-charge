"""B：待实现受限 EDF，并列时按接入时间和 session_id 稳定排序。"""


from src.common.schemas import PublicSnapshot


def schedule(snapshot: PublicSnapshot) -> dict[str, float]:
    raise NotImplementedError("由 B 实现受限 EDF。")
