"""B：待实现受限水位均分，达到单车上限后继续分配剩余额度。"""


from src.common.schemas import PublicSnapshot


def schedule(snapshot: PublicSnapshot) -> dict[str, float]:
    raise NotImplementedError("由 B 实现受限水位均分。")
