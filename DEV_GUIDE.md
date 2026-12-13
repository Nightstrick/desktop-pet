# DesktopPet「真白」个人维护与开发手册（DEV_GUIDE）

> 面向后续自己迭代、排错、扩展技能与动作素材的工程速查手册。本文档仅记录真实代码结构与已验证机制。

---

## 1. 系统架构总览

项目采用分层解耦 + 事件总线（`EventBus`）驱动设计，UI 渲染运行在 Qt 主线程，大模型 HTTP 请求与大图精灵解码各自运行在独立的 `QThread` 后台线程中，避免阻塞桌面动画与交互。

```mermaid
flowchart TD
    User["桌面用户交互（点击 / 拖拽 / Alt+Space / 托盘）"] --> UI
    subgraph UI["UI 展示层 (src/pet/ui/)"]
        PetWindow["PetWindow 360x360透明窗<br/>渲染540x540 HD帧 + 24fps真实时钟"]
        Bubble["Bubble & ConfirmBubble<br/>RichText路径跳转 + 高危弹窗"]
        Chat["ChatInputBar & ChatHistoryPopup<br/>状态灯 / 快捷指令 / 历史点击跳转"]
        Settings["SettingsDialog (5标签940x680)<br/>主题 / 动作剧场 / AI / 技能 / 便签"]
        Tray["Tray 系统托盘"]
    end

    App["PetApp (src/pet/app.py)<br/>总装配器 & 线程安全桥接"]
    Bus["EventBus (src/pet/core/event_bus.py)"]
    UI <--> App
    App <--> Bus

    subgraph Core["核心运行层 (src/pet/core/)"]
        Config["Config (pet_config.json)"]
        SM["StateMachine (26 PetState + ALLOWED)"]
        Assets["AssetManager (LRU=6 + QThread异步解码 + 2x缩略图)"]
        Behavior["BehaviorManager (1.5s键鼠场景感知 + 权重轮换 + 巡逻)"]
    end

    App <--> Core
    SM --> Bus
    Behavior --> Bus

    subgraph Brain["智能体大脑 (src/pet/agent/)"]
        Worker["AgentWorker (QThread)"]
        Agent["Agent (人设 + 记忆 + 二次总结 + L0规则兜底)"]
        LLM["OllamaLLM / OpenAICompatibleLLM"]
        Parser["parse_tool_call (5层JSON容错 + 白名单防误触)"]
        Worker --> Agent
        Agent --> LLM
        Agent --> Parser
    end

    App <--> Worker

    subgraph SkillsServices["技能与常驻服务 (src/pet/skills/ & services/)"]
        Base["REGISTRY (24个@skill) + execute门卫"]
        Services["TimerService / NotesService / HotkeyService"]
        Base --> Services
    end

    Agent --> Base
```

---

## 2. 目录结构与模块职责

```text
desktop-pet/
├── assets/
│   ├── animations.json          # 26 套动作清单（cols/frames/fps/size/loop/next）
│   ├── sprites/                 # 预处理 540x540 透明精灵网格大图（*_sheet.png，不入Git）
│   └── thumbs/                  # 预处理 256x256 设置中心缩略图（*.png，不入Git）
├── src/pet/
│   ├── __main__.py              # 启动入口（python -m pet）
│   ├── app.py                   # PetApp 总装配：UI、事件总线、服务、大模型、自主行为
│   ├── paths.py                 # 路径解析（兼容源码目录与 PyInstaller _MEIPASS/_internal）
│   ├── core/
│   │   ├── constants.py         # DEFAULT_BASE_SIZE=360, DEFAULT_FPS=24 等全局常量
│   │   ├── config.py            # DEFAULTS 默认配置与 Config 读写
│   │   ├── event_bus.py         # 发布-订阅事件常量与总线实例 bus
│   │   ├── logging.py           # logs/pet.log 日志与 log_swallowed 辅助
│   │   ├── state_machine.py     # 24 个 PetState、STATE_META、ALLOWED 转换表、force_to
│   │   ├── asset_manager.py     # AnimationClip、OrderedDict LRU(max=6)、QThread 异步加载
│   │   └── behavior.py          # BehaviorManager：打字/窗口感知、权重轮换、巡逻、久坐提醒
│   ├── agent/
│   │   ├── llm.py               # OllamaLLM（自动前缀匹配）/ OpenAICompatibleLLM / API_PRESETS
│   │   ├── parser.py            # strip_think_tags + 5 层 JSON 解析与白名单防误触
│   │   ├── memory.py            # Memory 滑动对话窗口
│   │   ├── agent.py             # build_system_prompt、Agent、二次总结、L0 离线规则引擎
│   │   └── worker.py            # AgentWorker(QThread) 异步对话与异步高危确认
│   ├── services/
│   │   ├── timer_service.py     # TimerService（多并发命名倒计时 + QTimer 安全调度）
│   │   ├── notes_service.py     # NotesService（pet_notes.json 便签/待办 CRUD 持久化）
│   │   └── hotkey_service.py    # Win32 RegisterHotKey 全局呼出热键（默认 Alt+Space）
│   ├── skills/
│   │   ├── base.py              # @skill 装饰器、REGISTRY、execute() 权限/确认门卫
│   │   └── builtin/             # 10 个模块共注册 24 项技能
│   │       ├── system.py        # get_time, open_app, open_url, take_screenshot, lock_screen, system_power
│   │       ├── files.py         # search_files(BFS), open_path, read_file_preview
│   │       ├── clipboard.py     # read_clipboard, write_clipboard（Win32 CF_UNICODETEXT）
│   │       ├── notes.py         # add_note, list_notes, complete_note
│   │       ├── timer.py         # set_timer, manage_timers
│   │       ├── productivity.py  # calculate（安全AST计算器）, get_weather（wttr.in）
│   │       ├── window_ctrl.py   # list_windows, focus_window, show_desktop
│   │       ├── monitor.py       # system_status（CPU/内存/电量/磁盘）
│   │       ├── media.py         # media_control（音量/静音/上一首/下一首/暂停播放）
│   │       └── shell.py         # run_command（高危二次确认 + allow_shell_skill 开关）
│   └── ui/
│       ├── icons.py             # 2x Retina 线性矢量 QIcon 绘制（无 emoji 图标）
│       ├── theme.py             # 3 套主题(snow_blue/midnight/sakura)、ToggleSwitch/SegmentedControl/InsetGroup
│       ├── path_links.py        # [[petpath:...]] 令牌编码、RichText HTML 渲染与 Explorer 跳转
│       ├── pet_window.py        # 主透明窗口：pixel hit-test、24fps time.monotonic() 帧步进
│       ├── bubble.py            # Bubble（RichText 可点击路径 + 复制/关闭）与 ConfirmBubble
│       ├── chat_input.py        # Raycast 风格输入胶囊 + ChatHistoryPopup 抽屉
│       ├── settings_dialog.py   # 5 标签偏好设置中心 + 动作剧场 + 模型测速
│       └── tray.py              # 系统托盘菜单与通知
├── tools/
│   ├── webm_to_sprite.py        # .webm -> 540x540 *_sheet.png + 256x256 thumb + animations.json
│   └── start_ollama.bat         # 一键启动 Ollama 并预热 qwen2.5:3b
└── tests/                       # unittest 自动化测试（test_core / test_skills / test_agent / test_v2_upgrades）
```

---

## 3. 26 套动作、缓存机制与隐私安全场景感知

### 3.1 26 状态分类
在 `src/pet/core/state_machine.py` 中定义：
- **待机与休息（4）**：`idle`（常驻循环）、`sleepy`（单次→自动入睡）、`sleep`（循环深睡）、`curious`（单次好奇张望）
- **情绪反应（10）**：`happy`、`shy`、`angry`、`surprised`、`sad`、`smug`、`excited`（以上单次）、`thinking`（托腮思考）、`thinking_ponder`（抱臂沉思）、`thinking_muse`（背手望天，以上循环并在 AI 思考时轮换）
- **对话与移动（3）**：`speaking`、`walk`、`run`（循环，朝右行走时通过 `set_flipped(True)` 水平镜像）
- **日常陪伴与互动（9）**：`wave`、`stretch`、`eat`、`drink_tea`、`peekaboo`（以上单次）、`read_book`、`coding`、`music`、`drag`（以上循环）

### 3.2 高清素材解码与 24fps 防慢放
1. 每套动作在 `assets/sprites/<name>_sheet.png` 为 `540×540` 网格大图（单张约 5–31 MB），设置中心的预览图单独存放在 `assets/thumbs/<name>.png`（`256×256`，24 张缩略图可约 37ms 全部读完）。
2. `AssetManager` 使用 `OrderedDict` LRU 缓存（默认 `max_cached_clips=6`，`idle` 永久置顶不淘汰），状态切换调用 `get_async()` 丢进 `QThread` 解码，不卡主线程 UI。
3. `PetWindow._next_frame()` 使用 `time.monotonic()` 真实时钟计算当前帧下标，配合逻辑窗口 `360×360`（缩放前）绘制 `540×540` 原画（支持高清高分屏），杜绝 Qt 定时器抖动导致的动画慢放。

### 3.3 隐私安全的场景与打字感知（`BehaviorManager`）
- **零键盘钩子 / 零按键记录**：`_on_sense_tick()`（1.5 秒一次）仅调用 Win32 `GetLastInputInfo()`（获取全局键鼠最后输入毫秒时间戳）与 `GetCursorPos()`（鼠标坐标）和 `GetForegroundWindow()` / `GetWindowTextW()`（当前前台窗口标题）。
- **触发条件**：
  - 当系统输入时间戳推进，且鼠标几乎静止（`dx, dy <= 6`）或当前窗口属于编程/终端类标题（`_CODE_APP_HINTS`）连续 2 个周期时，认定用户在专注敲代码，平滑切换 `PetState.CODING`（陪你写代码）；持续约 45 秒或停手后伸懒腰（`STRETCH`）休息。
  - 日常随机小动作采用 `_pick_weighted_ambient()`，结合「距离上次播放时间（久未播放加权 2.6x）」「早/中/晚时段权重」「当前前台窗口类型（听歌软件加权 `MUSIC`、文档/阅读加权 `READ_BOOK`/`DRINK_TEA`）」，让 26 套动作均衡露面。
  - 可在设置「动作剧场 -> 场景与打字感知联动」一键关闭。

---

## 4. Agent 大脑、防误触与文件跳转链路

### 4.1 减少大模型把闲聊误判为工具调用
1. **Prompt 正反例 50/50 平衡（`agent.py` `build_system_prompt()`）**：同时提供 6 个真工具正例与 6 个高迷惑度闲聊反例（含「今天天气真好」「写了一下午Java代码好累」「Python和Java哪个好学」「时间过得真快」等含高频工具关键词的句子），强制模型在非操作意图时禁止输出 `{...}`。
2. **五层解析器严格拦截（`parser.py` `parse_tool_call()`）**：
   - 第 2 层从自然语言扣 `{...}` 时，若外围文本超过 60 字符或超过 2 行（典型多行讲解/科普），直接判为纯聊天返回 `(None, {})`。
   - 第 4 层正则兜底仅接受 80 字以内、行首 `tool: <name>` 的短指令。
   - 第 5 层要求 `"tool"` 键（或 `"name"` 同时带 `args`/`arguments`/`parameters`），并且当传入 `registry_names` 时严格要求技能名必须在花名册内。

### 4.2 安全文件/文件夹 BFS 搜索与点击跳转 Explorer
- `files.py` 中的 `_search_in_roots()` 使用 **BFS（`collections.deque` + `os.scandir`）** 按目录层级从浅到深同时扫描文件夹与文件（`MAX_DEPTH=6`, `MAX_SCAN_ITEMS=15000`），避免深度优先遍历被 `Desktop\Agent` 等大目录耗尽预算而漏掉 `Desktop\文档\java作业`。
- 返回结果通过 `path_links.make_path_token(path, label)` 编码为 `[[petpath:<abs_path>|<label>]]`：
  - `Bubble` 与 `ChatHistoryPopup` 使用 `path_links.render_rich_html()` 将令牌或真实存在的 `C:\...` 路径渲染为可点击超链接，同时保留 `strip_path_links()` 供剪贴板复制纯文本路径。
  - 点击文件夹调用 `os.startfile(p)`，点击文件调用 `subprocess.Popen(["explorer", "/select,", str(p)])` 直接高亮定位。

---

## 5. 常见扩展配方（How-To）

### 5.1 新增一个 `@skill` 技能
1. 在 `src/pet/skills/builtin/` 下新建模块或加入现有文件（若新增 `.py` 文件，务必在 `src/pet/skills/builtin/__init__.py` 导入它）：
```python
from pet.skills.base import skill

@skill(
    name="my_skill",
    description="一句话说明功能与何时使用（会直接放进 LLM Prompt）",
    parameters={
        "param_a": {"type": "string", "description": "参数说明"}
    },
    category="实用",           # 设置页分组标题
    dangerous=False,           # 高危操作设为 True，触发 ConfirmBubble 二次确认
    summarize_with_llm=False,  # True 时工具结果会再喂给 LLM 口语化总结
    emotion="happy",           # 执行后自动触发的真白表情（对应 PetState.value）
)
def my_skill(param_a: str, ctx=None) -> str:
    return f"执行完成：{param_a}"
```
2. 若希望在无大模型（离线规则模式）下也能口语触发，在 `src/pet/agent/agent.py` 的 `_fallback_rule_engine_rich()` 中补一条正则规则。

### 5.2 新增或替换 `.webm` 透明动画素材
1. 将透明背景 `.webm` 放入 `tools/webm_to_sprite.py` 读取目录或用命令行指定单文件/目录：
```powershell
.\.venv\Scripts\python.exe tools\webm_to_sprite.py --input "<原始webm目录>" --size 540 --thumb-size 256
```
2. 若新增全新动作状态：需同步更新 `src/pet/core/state_machine.py` 的 `PetState`、`STATE_META`、`ALLOWED`，以及确认 `assets/animations.json` 已生成对应键名。

### 5.3 新增主题或设置项
- **新配色主题**：在 `src/pet/ui/theme.py` 的 `THEMES` 字典复制一套字段（含 `is_dark`），`SettingsDialog` 会自动读取并在「外观与窗口」生成主题卡。
- **新配置项**：`core/config.py` `DEFAULTS` 加默认值 → `ui/settings_dialog.py` 构造控件并接通 `_load_values()` / `_collect_settings()` → `app.py` `apply_settings()` 读取生效。

---

## 6. 核心踩坑记录与开发铁律

1. **禁止从工作线程碰 Qt GUI**：`AgentWorker` / `_ProbeWorker` 等子线程内只能发射 Qt `Signal`，绝不能在里面直接触发 `QTextBrowser.setHtml()`、`QLabel.setText()` 或操控 `QWidget`。
2. **Win32 `ctypes` 显式签名**：64 位 Python 调 `user32` / `kernel32` 时，任何返回句柄或指针（如 `GlobalLock` / `GetClipboardData` / `GetForegroundWindow`）的函数，**必须**显式声明 `.argtypes` 与 `.restype`（如 `ctypes.c_void_p`、`wintypes.HWND`），否则默认 32 位 `c_int` 会截断 64 位指针导致崩溃。
3. **隔绝 Windows 11 系统深色模式穿透**：浅色主题下 `QScrollArea` 必须给 `inner`（`#ScrollPage`）和 `viewport`（`#ScrollViewport`）分别设置 `QPalette` 并用 ID 选择器写 QSS；绝不能对裸 `QWidget` 或 `QFrame` 全局写 `background-color`（否则会把所有子 `QLabel` 的背景一起染脏）。
4. **`QTextBrowser` 自定义协议跳转坑**：必须同时设置 `setOpenLinks(False)` 与 `setOpenExternalLinks(False)`，否则点击 `petpath://` 会把聊天记录框导航成空白页。
5. **大体积资产不进 Git**：`assets/sprites/*.png`、`assets/thumbs/*.png`、`pet_config.json`、`pet_notes.json`、`docs/` 均已列入 `.gitignore`，只提交代码与 `assets/animations.json`。

---

## 7. 日常运行、测试与打包速查

```powershell
# 启动桌面宠物（推荐）
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m pet

# 启动本地 Ollama 并预热 qwen2.5:3b
.\tools\start_ollama.bat

# 运行全套自动化测试（无界面 offscreen 模式）
$env:PYTHONPATH = "src"
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
