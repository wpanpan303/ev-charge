"""B：待实现两阶段 LP：先减少缺电，再尽早交付；失败退回受限 EDF。"""


from src.common.schemas import PublicSnapshot


def schedule(snapshot: PublicSnapshot) -> dict[str, float]:
    raise NotImplementedError("由 B 实现服务优先滚动 LP。")
