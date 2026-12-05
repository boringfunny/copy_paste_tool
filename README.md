# 快速复制文本工具

管理常用文本，并在固定的【剪切板记录】页签中保存 Windows 剪切板历史。

## 更新记录

### 2026-12-05：新增剪切板记录功能

- 新增固定历史页签，自动保存文本与图片，支持精确去重、最近复制日期排序和再次复制。
- 增加记录开关、文本搜索、图片预览、单条删除及清空记录；历史数据独立保存在 `data/`。
- 使用后台监听与存储、分页加载和缩略图缓存，保留普通页签的虚拟列表及自适应条目高度。
- 已通过 24 项测试（含真实 Windows 剪切板集成测试），并验证打包 EXE 的采集、去重、重启恢复和开关设置。

## 剪切板记录

- 首次默认启用，记住开关；最小化时继续记录，关闭程序即停止。启动和重新启用时不收录剪切板原有内容。
- 支持文本、截图、应用复制的图片及资源管理器中复制的图片文件。多张图片各自记录；混合文件列表、其他文件及不能解码的图片不加入。
- 文本按原文精确去重；图片按校正方向后的 RGBA 像素和尺寸去重。同一条内容再次复制时更新时间并移到顶部。
- 条目右下角显示最近复制日期。图片提供缩略图和原图查看，复制时使用完整图像；动画图片只保存第一帧。
- 关闭记录后仍可浏览和复制，但不更新时间。历史全部保留，可单条删除或确认后清空；搜索框只检索文本。
- 历史存于程序旁的 `data/clipboard_history.sqlite3`，完整图片和缩略图分别存于 `data/images/` 与 `data/thumbnails/`。首次有效记录产生时才创建目录。
- 普通页签与开关设置保存在程序旁的 `data.json`；历史记录不混入其中。备份时一并复制 `data.json` 和整个 `data/`。
- 剪切板通知到达后尽快读取；如果其他程序在读取前覆盖内容，已被覆盖的内容无法恢复。

## 运行与构建

Windows，Python 3.14，带 Tcl/Tk。安装 `requirements.txt` 中的 Pillow 后运行：

```powershell
python -m pip install -r requirements.txt
python main.py
python -m unittest discover -s tests -v
python -m pip install PyInstaller
python -m PyInstaller --noconfirm main.spec
```

现有 `main.spec` 的 Tcl/Tk 路径指向本机 Python 安装；其他电脑需按安装目录调整。打包程序为 `dist/main.exe`，运行时使用 EXE 同目录的数据。

真实 Windows 剪切板测试会暂时替换剪切板内容，最后恢复测试前支持的内容格式；单独启用：

```powershell
$env:RUN_CLIPBOARD_INTEGRATION = '1'
python -m unittest discover -s tests -p test_windows_clipboard.py -v
Remove-Item Env:RUN_CLIPBOARD_INTEGRATION
```

## 开发前回滚点

剪切板功能开发前的版本：提交 `347a1dc`，远端标签 `pre-clipboard-history-2026-12-05`。

在单独目录检出该版本，不覆盖当前修改：

```powershell
git worktree add --detach ../copy_paste_tool_pre_clipboard pre-clipboard-history-2026-12-05
```

本机还保留 `.tools/backups/pre-clipboard-history-2026-12-05-180827/`，包含旧程序、EXE、数据和 SHA-256 清单。
