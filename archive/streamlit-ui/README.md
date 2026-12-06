# 归档：深色 Streamlit 展示层

这套九页界面（`ui/app.py` + `ui/kit/` + 各 `*_view.py`）曾是仓库的默认看板，现已由 `web/` 的 Vue 正式版界面取代，**归档保留、不再维护**。

需要临时恢复时：

```powershell
git show v1.0-20261206:ui/app.py > ui/app.py
# 或从 git 历史整目录取出：
git checkout v1.0-20261206 -- ui
```

注意：恢复后还需把 `start_demo.py` 里的 Streamlit 启动段加回来。
