"""A：车辆表和功率曲线；B：策略比较和指标；C：事件日志和运行控制。

B 的组件在 `ui/components_b.py`（满足率卡片 + 策略比较图），只读 `metrics.json`，
不改本文件的接口。用法：
    from ui import components_b
    components_b.render_satisfaction_cards(components_b.load_metrics(run_dir), meta, st=st)
    components_b.render_comparison_chart(components_b.load_comparison("runs/.../comparison.json"), st=st)
"""
