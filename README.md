# 桌面智能体宠物「真白」（DesktopPet）

基于 **PySide6**、**大语言模型（LLM）** 与 **流式语音合成（TTS）** 开发的 Windows 透明桌面智能体宠物。常驻桌面、不切窗口即可完成日常系统操作、多轮对话、双语语音陪伴、效率管理与高危操作安全确认。

> 📘 架构细节、扩展技能与排错指南另见：[DEV_GUIDE.md](DEV_GUIDE.md)

---

## 核心特性

### 1. 26 套高清透明动画 + 单图集内存瘦身
- **540px 高清直绘与低内存**：基于 FFmpeg + Pillow 生成 `540×540` 网格雪碧图与 `256×256` 缩略图；`AssetManager` 采用**单张雪碧图按帧矩形直绘**（不再预切复制 144 份独立 `QPixmap`，加载峰值直降 67%）+ 紧凑 **LRU 缓存（默认 2 套）** + 隐藏时 `trim_memory()` 自动回收，稳态内存仅约 **400 MB**。
- **24fps 真实时钟与防误触**：`PetWindow` 按 `time.monotonic()` 推进帧索引不慢放；点击穿透检测仅读取单像素 alpha；应用启动时通过 `SingleInstanceGuard` 防止重复多开。
- **隐私安全场景感知**：`BehaviorManager` 仅读取键鼠最后活动时间戳与前台窗口标题（**绝不记录任何按键内容**），打字写代码时真白自动陪你敲代码，听歌/看文档时智能切换日常陪伴动作，支持自由散步、连戳彩蛋与久坐提醒。

### 2. 三语双语对照 + 真白本地/云端流式语音（TTS）
- **三后端自由切换**：
  1. **本地 GPT-SoVITS**（`v5turbo` 真白原声 + 8 种精选情绪参考音，零额外依赖 `winmm.dll waveOut` 流式边下边播，首包 ~1.3s）；
  2. **云端 Gemini Flash TTS**（支持情绪风格提示词）；
  3. **通用 OpenAI 兼容 `/audio/speech`**。
- **中 / 日 / 英三语与双语对照**：切换日语或英语语音时，单次 LLM 调用同时生成目标语朗读稿与 `[中]` 对照译文，气泡、连续对话窗与历史记录同步呈现双语对照，语音仅朗读目标语种。
- **三层防拖音与自然节奏**：采用防塌缩采样（`top_p=1.0, top_k=15, temperature=0.95, repetition_penalty=1.45`）+ 句末止符规整 + 纯 Python 40ms 帧级声学拖音检测与多路自动重试 + 异常长停顿压紧，彻底消除长拖音、叹气卡顿与漏句。
- **智能内存/显存治理与零尾词截断**：改为「开语音键单次直载拉起 + 关语音键立即释放」，启动与切语自动执行静默 CUDA Graph / G2P 预热（预热后首句 ~0.7–1.5s），并内置 **30 分钟空闲 + 95% 物理/提交内存双守卫**（触发时同步关闭本地模型与语音键）；`WinMMStreamPlayer` 追加 360ms 硬件尾垫与柔和句尾阈值，彻底杜绝最后一个词被截断。
- **音泡同步与短句缓存**：首包出声瞬间同步弹出并锁定气泡，播完后柔和收尾；45 字内常用短句自动本地 WAV 缓存命中秒播。

### 3. 双模防误触 AI 大脑与 26 项 `@skill` 技能
- **多模型支持与离线兜底**：支持在线 OpenAI 兼容 API（DeepSeek、通义千问、硅基流动、Kimi、智谱、OpenAI 等）、本地 Ollama 以及纯离线 L0 规则引擎；平衡正反例 Prompt + 五层容错白名单 JSON 解析器减少闲聊误调工具，并输出 `[emo:...]` 语义情绪标签。
- **11 组模块共 26 项内置技能**：
  - **文件与跳转**：`search_files`（BFS 广度优先同时搜文件夹与文件，气泡/对话窗中**点击路径直达 Windows 资源管理器**）、`open_path`、`read_file_preview`。
  - **校园网与网络**：`connect_campus_wifi`（SNNU 校园网离线一键认证 + Win32 电源恢复/开盖/解锁与 Qt NLM 网络事件协同监听 + DHCP 多阶段静默重试无感重连）、`open_url`（支持自定义浏览器与默认搜索引擎）。
  - **效率工具**：`add_note` / `list_notes` / `complete_note` / `delete_note`（支持自然语言时间与单次/每天/工作日/每周/每月/自定义间隔提醒）、`set_timer` / `manage_timers`（多并发番茄钟/倒计时）、`take_screenshot`（全屏或区域框选截图 + 桌面贴图）、`calculate`、`get_weather`、`read_clipboard` / `write_clipboard`。
  - **系统与窗口**：`get_time`、`open_app`、`list_windows`、`focus_window`、`show_desktop`、`system_status`、`media_control`。
  - **高危操作二次确认**：`lock_screen`、`system_power`、`run_command` 必须经过确认弹窗才会执行。

### 4. 精致桌面 UI 套件（4 套主题 + 全局字体/字号热切换）
- **4 套主题 & 全局字体字号引擎**：素瓷浅色 / 曜石深色 / 和纸樱霞 / 星穹夜语，支持 **思源黑体 / MiSans / 思源宋体 / 微软雅黑** 4 档字体与 **紧凑 / 标准 / 舒适大字** 3 档字号实时联动，跨所有窗口即时生效且隔绝系统深色模式串色。
- **完整交互界面**：
  - **双轨星环右键浮盘**（`PetQuickMenu`）：饱满 Bold 字重与宽字距排版的新月 4 主瓣（内置实时待办数与倒计时徽标）+ 内轨 3 颗双行卫星胶囊（`校园网 SNNU` / `电脑状态 SYSTEM` / `显示桌面 WIN+D`）+ 底部双拼三态语音与系统底座，严格贴身零遮挡且支持左右屏幕自动镜像与右键秒关；
  - **连续对话窗口**（`ChatWindow`）与 **悬浮输入胶囊**（`ChatInputBar`）：双形态一键互切，支持自定义 Q 版头像、多轮双语展示与自动跟随最新回复；
  - **可选中复制气泡**（`Bubble`）：支持鼠标划选复制、路径直跳与选中防误隐藏；
  - **独立效率浮窗与新设置中心**：日历与便签（`NotesWindow`）、专注计时与迷你胶囊（`TimerWindow`）、框选截图与桌面置顶贴图（`RegionCaptureOverlay` / `PinnedScreenshotWidget`）、带 `Ctrl+F` 全局搜跳转、衬线铭牌、26 项中文技能开关与自定义头像替换的 6 标签设置中心（`SettingsDialog`）。

---

## 项目结构一览

```text
desktop-pet/
├── assets/
│   ├── animations.json          # 26 套动作清单（网格坐标、帧率、循环与跳转）
│   ├── ui/                      # 对话窗横幅图（chat_banner.png；支持放入 mashiro_avatar.png 自定义头像）
│   ├── voice_refs/manifest.json # 8 种情绪参考语音清单（.wav 原声文件不入 Git）
│   ├── sprites/                 # 540×540 透明雪碧图（不入 Git）
│   └── thumbs/                  # 256×256 动作缩略图（不入 Git）
├── src/pet/
│   ├── __main__.py              # 程序入口与单实例防多开检查
│   ├── app.py                   # PetApp 总指挥：装配窗口、行为、AI、语音与事件总线
│   ├── paths.py                 # 源码与 PyInstaller 打包路径统一解析
│   ├── core/                    # 状态机、单图集素材管家、自主行为、配置、事件总线、单实例锁
│   ├── agent/                   # LLM 客户端、对话记忆、五层解析器、双语/情绪 Agent、后台线程
│   ├── services/                # 流式 TTS（含防拖音与空闲休眠）、便签、计时、校园网、全局热键
│   ├── skills/                  # @skill 注册机制与 11 组 26 项内置电脑操作技能
│   └── ui/                      # 透明主窗、气泡、对话窗、输入条、右键浮盘、截图、便签、计时、设置、托盘
├── tools/                       # 动画切图工具 webm_to_sprite.py / Ollama 启动脚本等
└── tests/                       # unittest 自动化测试（59 项核心、技能、Agent、语音、校园网与 UI 用例）
```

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

# 3. 准备透明动画精灵图与缩略图（若尚未生成）
python tools\webm_to_sprite.py --input "<你的透明webm目录>" --size 540 --thumb-size 256

# 4. 启动桌宠「真白」
$env:PYTHONPATH = "src"
python -m pet
```

---

## 日常交互速查

- **左键拖动**：自由移动真白，松手自动记住位置
- **左键单击**：触发互动表情与台词（深睡时会先伸懒腰；3 秒内连戳 5 次触发鼓腮生气彩蛋）
- **左键双击 / `Alt+Space`**：呼出悬浮快捷输入条（↑↓ 翻历史，点击展开可无缝切到连续对话窗）
- **右键真白**：呼出防遮挡指挥浮盘（一键切换中/日/英语音、开关语音、锁定位置、打开连续对话/日程/截图/计时/校园网/偏好设置）
- **右键系统托盘**：支持「显示/隐藏」「释放语音内存 / 显存」「偏好设置」等快捷操作
- **点击气泡或对话中的文件路径**：直接打开 Windows 资源管理器定位目标文件或文件夹

---

## 自动化测试与打包

```powershell
# 运行全套自动化测试（57 项用例，无界面 offscreen 模式）
$env:PYTHONPATH = "src"
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# 使用 PyInstaller 打包独立目录版 EXE（规格文件位于 build/DesktopPet.spec）
.\.venv\Scripts\pyinstaller.exe --noconfirm --clean build\DesktopPet.spec
```
