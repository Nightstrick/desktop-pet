# 桌面智能体宠物「真白」（DesktopPet v2.1）

基于 **PySide6** 与 **大语言模型（LLM）** 开发的 Windows 透明桌面智能体宠物软件。常驻桌面不切窗口即可完成日常系统操作、闲聊陪伴与安全确认交互，支持本地离线规则兜底、本地 Ollama（自动兼容 Qwen2.5 / Qwen3.5 / Qwen4）及通用 OpenAI 兼容外接 API。

> 📘 后续个人迭代、架构原理与扩展配方详见：[DEV_GUIDE.md](DEV_GUIDE.md)

---

## 核心特性

- **26 套高清透明动画与丝滑帧步进**：基于 FFmpeg + Pillow 生成 `540×540` 网格精灵图与 `256×256` 设置缩略图（含 `thinking` / `thinking_ponder` 抱臂沉思 / `thinking_muse` 背手望天 3 种思考形态）；`AssetManager` 采用 LRU 缓存 + `QThread` 异步解码；主窗口基于 `time.monotonic()` 真实时钟驱动 24fps 动画（360×360 逻辑窗口渲染高清帧，像素级 alpha 防误触，透明区域不遮挡下层桌面图标）。
- **场景与打字感知（隐私安全）**：`BehaviorManager` 仅通过系统键鼠最后输入时间戳与前台窗口标题关键词感知活跃节奏（**绝不记录任何按键内容**）——连续敲键盘时真白会自动进入 `coding` 陪你写代码，听歌/看文档时智能提高 `music` / `read_book` 权重，26 套动作按久未播放时间与时段均衡轮换；保留左键连戳 5 次鼓腮生气彩蛋、桌面左右散步/小跑巡逻与久坐休息提醒。
- **24 项通用电脑技能（`@skill` 插件体系）**：
  - **文件与跳转（BFS 搜索）**：`search_files`（广度优先同时搜文件夹与文件，桌面 `文档\java作业` 等深层目录一键直达）、`open_path`、`read_file_preview`；搜索结果在气泡与历史抽屉中**可直接点击跳转 Windows 资源管理器**并高亮文件。
  - **系统与窗口**：`get_time`、`open_app`（支持设置自定义别名与开始菜单自动扫描）、`open_url`（支持 B站/百度/必应/GitHub/知乎）、`take_screenshot`、`list_windows`、`focus_window`、`show_desktop`、`system_status`、`media_control`。
  - **效率与生活**：`set_timer` / `manage_timers`（多并发命名闹钟）、`add_note` / `list_notes` / `complete_note`（本地持久化便签待办）、`calculate`（安全 AST 算式与三角/开方）、`get_weather`、`read_clipboard` / `write_clipboard`。
  - **高危安全双确认**：`lock_screen`、`system_power`、`run_command` 必须经过高危确认弹窗（`ConfirmBubble`）或手动确认才会执行。
- **双模防误触 AI 大脑**：支持 **离线规则 / 本地 Ollama / 外接 API（DeepSeek、通义千问、硅基流动、Kimi、智谱、OpenAI）** 一键预设与实时模型探测；平衡正反例 Prompt + 五层容错白名单 JSON 解析器大幅降低闲聊误调工具的概率；断网时自动平滑降级 L0 本地规则引擎。
- **极简 5 标签偏好设置中心**：提供素瓷浅色 / 曜石深色 / 和纸樱霞三套配色、缩放/透明度实时预览、26 动作剧场（分类筛选与即点即演）、AI 人设切换、24 技能独立开关、默认浏览器与搜索引擎选择，以及便签计时实时管理。

---

## 快速启动

### 环境要求
- Windows 10 / Windows 11（64 位）
- Python 3.10+（推荐 Python 3.12 ~ 3.14）

### 从源码运行（PowerShell）

```powershell
# 1. 创建并激活虚拟环境
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. 安装运行依赖
python -m pip install -r requirements.txt

# 3. 准备 24 套透明动画精灵图与缩略图（若尚未生成）
python tools\webm_to_sprite.py --input "<你的透明webm目录>" --size 540 --thumb-size 256

# 4. 启动桌面宠物
$env:PYTHONPATH = "src"
python -m pet
```

---

## 日常交互速查

- **左键拖动**：移动真白，松手自动保存坐标（高概率附带俏皮落地反应）
- **左键单击**：轮换趣味反应（深睡时点击会先伸个懒腰再醒来；3 秒内连戳 5 次触发鼓腮生气）
- **左键双击 / 全局热键 `Alt+Space` / 托盘菜单**：打开 Raycast 风格悬浮输入胶囊（↑↓ 翻历史，点击历史按钮看记录与快捷指令）
- **点击气泡/历史中的链接路径**：直接呼出 Windows 资源管理器打开目录或选中目标文件

---

## 自动化测试

```powershell
$env:PYTHONPATH = "src"
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
