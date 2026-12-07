# 桌面智能体宠物系统（DesktopPet）

基于 **PySide6** 与 **大语言模型（LLM）** 开发的 Windows 透明桌面智能体宠物软件。常驻桌面不切窗口即可完成日常系统操作、闲聊陪伴与安全确认交互，支持本地离线规则兜底、本地 Ollama（自动兼容 Qwen2.5 / Qwen3.5 / Qwen4）及通用 OpenAI 兼容外接 API。

---

## 核心特性

- **透明悬浮与像素级防误触**：无边框置顶透明窗口（`FramelessWindowHint` + `WA_TranslucentBackground`），仅点击角色实体像素时响应点击与拖拽，透明角落不遮挡桌面图标操作；位置坐标自动持久化记住。
- **24fps 四态精灵图动画**：内置待机（`idle`）、开心（`happy`）、拖拽（`drag`）、打瞌睡（`sleep`）四套动作精灵图，预切帧缓存在内存，切换零延迟。
- **7 项零重依赖本机技能**：基于 `@skill` 装饰器统一注册管理，无需额外安装 `psutil` / `pyautogui` 等重型依赖：
  - `get_time`：获取当前精准日期、星期与时间
  - `set_timer`：跨线程安全后台倒计时，到点后桌面气泡 + 系统右下角通知双提醒
  - `system_status`：通过标准库 `ctypes` 调用 Windows 接口读取内存占用、电池电量与磁盘剩余空间
  - `open_app`：快速打开记事本、计算器、画图、浏览器、资源管理器、终端等常用软件
  - `media_control`：控制 Windows 系统静音、音量加减、播放/暂停、上一首/下一首
  - `search_files`：仅限桌面与我的文档目录只读搜索文件名，自动拦截 `..` 与路径符号
  - `lock_screen`：高风险锁屏技能，触发后需在对话中手动回复「确认」才会执行，回复「取消」则安全撤回
- **异步防卡顿与双模大脑**：通过 `AgentWorker(QThread)` 在后台线程请求大模型，界面动画全程流畅；支持剥离推理模型 `<think>` 标签与多层级 JSON 容错解析；断网或未开启大模型时自动无缝切回内置 L0 关键词规则引擎。
- **主动陪伴管家**：连续 60 秒无操作自动进入打瞌睡状态，点击或拖动即醒；默认每 45 分钟主动提醒主人喝水休息。

---

## 项目目录结构

```text
desktop-pet/
├── assets/
│   ├── animations.json          # 四套动作精灵图的尺寸、列数、帧数与帧率清单
│   ├── raw/                     # 原始透明 .webm 动作视频素材
│   └── sprites/                 # 预处理生成的 4 张网格精灵大图（*_sheet.png）
├── src/pet/
│   ├── __main__.py              # 启动入口（python -m pet）
│   ├── app.py                   # PetApp 总装配：UI、事件总线、服务、大模型与主动陪伴
│   ├── paths.py                 # 路径解析：兼容源码模式与 PyInstaller 6 目录分离
│   ├── agent/                   # Agent 大脑：agent.py / worker.py / llm.py / parser.py / memory.py
│   ├── core/                    # 基础架构：asset_manager.py / behavior.py / config.py / event_bus.py / state_machine.py / logging.py
│   ├── services/                # 常驻服务：timer_service.py（跨线程安全倒计时）
│   ├── skills/                  # 技能网关与内置技能：base.py 及 builtin/（system / timer / monitor / media / files）
│   └── ui/                      # 桌面界面：pet_window.py / bubble.py / chat_input.py / tray.py
├── tests/                       # unittest 自动化单元测试（test_core.py / test_skills.py / test_agent.py）
├── tools/                       # 素材转换脚本（webm_to_sprite.py 等）
├── requirements.txt             # 运行依赖（PySide6>=6.10, Pillow>=10.0）
└── README.md                    # 项目说明文档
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

# 3. 设置源码路径并启动桌宠
$env:PYTHONPATH = "src"
python -m pet
```

---

## 大模型配置（三种运行模式）

1. **零配置离线模式（默认开箱即用）**：无需安装 Ollama 也不需 API Key，遇到问候或常见任务会自动进入 L0 本地关键词规则兜底。
2. **本地 Ollama 模式**：启动本机 Ollama 服务（默认 `http://127.0.0.1:11434`）并拉取模型（如 `ollama pull qwen2.5:3b` 或 `qwen3.5:4b`、`qwen4`），程序会自动按版本号匹配本地已安装的 Qwen 模型。
3. **外接兼容 API 模式（DeepSeek / 通义千问等）**：在程序目录编辑 `pet_config.json`，或直接通过环境变量注入（环境变量优先级更高）：

```json
{
  "llm_provider": "api",
  "llm_base_url": "https://api.deepseek.com/v1",
  "llm_api_key": "请填入你的API_KEY",
  "llm_model": "deepseek-chat"
}
```

支持的环境变量：`PET_LLM_PROVIDER`、`PET_API_BASE_URL`、`PET_API_KEY`、`PET_LLM_MODEL`、`PET_OLLAMA_HOST`。

---

## 日常交互与指令示例

- **左键拖动**：自由移动桌宠，松手自动保存坐标
- **左键单击**：触发开心表情（在打瞌睡时点击即唤醒）
- **左键双击 / 右键菜单 / 托盘菜单**：打开悬浮圆角输入条与桌宠对话
- **口语指令示例**：
  - `现在几点了`
  - `帮我设一个 10 秒的倒计时`
  - `看看电脑内存和电量还剩多少`
  - `打开记事本` / `把电脑静音` / `帮我找桌面上的报告文件`
  - `把电脑屏幕锁了`（触发高危拦截后，需手动输入 `确认` 或 `取消`）

---

## 自动化测试与打包

### 运行 20 项自动化单元测试

```powershell
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
```

### 打包为独立可执行程序（PyInstaller 6）

```powershell
python -m pip install pyinstaller
pyinstaller --noconfirm --onedir --noconsole `
  --name DesktopPet `
  --paths src `
  --add-data "assets;assets" `
  --hidden-import pet.skills.builtin.system `
  --hidden-import pet.skills.builtin.timer `
  --hidden-import pet.skills.builtin.monitor `
  --hidden-import pet.skills.builtin.media `
  --hidden-import pet.skills.builtin.files `
  src\pet\__main__.py
```

打包结果位于 `dist\DesktopPet\DesktopPet.exe`（发布分发时请连同同级 `_internal\` 文件夹一起携带）。
