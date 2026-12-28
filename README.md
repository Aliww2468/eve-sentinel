# EVE-Sentinel（欧服宁静双通道预警终端）

> 当前版本：**`v1.3.0`** · [下载最新安装包 / 查看更新日志](https://github.com/Aliww2468/eve-sentinel/releases) · [更新公告](ANNOUNCEMENTS.md) · [性能基准](docs/PERFORMANCE.md) · [Mod 开发文档](docs/MOD_DEVELOPMENT.md)

面向 **EVE Online 欧服宁静（Tranquility）** 的纯只读本地战术星图与双通道预警工具，结合 **聊天日志（Chatlogs）跳数引擎** 与 **本地频道（Local）视觉识别**，提供实时战术星图、电脑警报音 / Windows 语音播报（TTS）、9 大手机 / IM 推送渠道与开放式 **Mod 扩展中心**。

> 合规声明：本工具仅读取客户端主动生成的纯文本 `Chatlogs` / `Gamelogs` 文件及屏幕/窗口只读图像，**不读取或修改游戏内存、不注入进程、不执行任何自动键鼠操作**。

---

## 核心特性

1. **战术星图主界面与交互体验**
   - 内置 **SMT / DOTLAN 风格 65 星域规整星图** 与 **周边 N 跳星门拓扑图**，支持滚轮缩放、拖拽平移、双击跨区跳转、威胁脉冲路径追踪与 30 FPS 丝滑动画。
   - 内置 EVE 官方 SDE **8,490 星系与 114 星域简体中文译名**（默认中文优先，支持星图工具栏 `中/英` 一键切换及双语联想搜索）。
   - 多开角色视角切换、可折叠 HUD 浮层、DirectWrite 平滑抗锯齿字体与 HiDPI 离屏缓存。
   - **9 套全界面 + 星图同步语义主题**：曜石月白（默认推荐）、曜石冰青、曜石星辉 3 套纯黑护眼流光主题，以及深空舰桥蓝、艾玛鎏金殿堂、盖伦特翡翠星云、米玛塔尔赤铜战舰、三神裔星渊紫、晨曦明净浅色 6 套经典主题；全局纯 `QPainter` HiDPI 矢量线框图标与文本对比度 ≥ `4.5:1`，切换即时生效。
   - **精简导航与统一防呆体验**：顶栏与星图工具栏精简收纳（「更多」/「显示选项」菜单），顶部 6 大短页签支持拖拽排序与右键恢复；通用设置 5 分组 + 顶部统一保存与未保存提示；内置 4 步黑底白光引导 + 5 步柔光聚光灯导览、**全局滚轮防误改设置**，以及 **暂停监控醒目警示**。

2. **联盟日志监控与智能定位**
   - 原生兼容欧服中/英文客户端 `UTF-16-LE` 聊天日志（自动处理 `\ufeff`、星系尾部 `*`、多开同频道跨文件去重及启动静默回填近 30 分钟联盟动态）。
   - **Chatlogs 智能定位与防呆**：自动读取 Windows 真实「文档」目录（兼容迁盘与 OneDrive 重定向），误选启动器/调试日志目录时自动纠错，选到父目录时自动钻入 `Chatlogs`。
   - 自动解析 `本地_*.txt` / `Local_*.txt` 追踪多开角色所在星系，**无需配置 ESI OAuth**；灵活解析星系/舰名任意顺序、人数、`clr`/`clear` 清场、击杀、`nv` 与 `gate camp`。

3. **Local 混合视觉识别（抗透光 + OCR 去重）**
   - 支持 **按窗口捕捉**（Win32 `PrintWindow`，遮挡仍可抓取）与 **桌面坐标捕捉**（`mss`）切换；按窗口类名（`trinityWindow` / `triuiScreen`）与面积过滤 **EVE-O Preview 缩略图** 与 Overlay 干扰项。
   - 默认仅启用 **红名检测**（橙名 / 白名 / 顶部人数栏 OCR 上涨可按需勾选）；内置 **3 道防太空星云透光过滤** 与 **0–100% 识别可信度**（`min_confidence` 默认 `65%`）。
   - **同红名只响应一次（双通道去重）**：开启 `dedup_hostile_once`（默认开启）后，本地视觉通过轻量 OCR 提取红/橙名角色名（带字形签名缓存与单字抖动容忍）并在标题中直接显示新红名，TTL 内切界面、进友军或短时进出星门不重复报警；无名字列兜底模式下持续干净超过 `max(15s, cooldown_seconds)` 才重置，过门立即清空旧星系记录。联盟频道同星系在 `clr` 清场或 TTL 到期前不重复强提醒。

4. **超低 CPU / 内存占用与稳健更新**
   - 星图局部脏区（`QRegion`）重绘（单条路线平均重绘面积 `3.9%`，隐藏停表并释放至 `0 MiB` 缓存）+ 同窗口多区共享单次抓帧 + 单线程轻量 `TextRecognizer` + LRU 缓存，详见 [性能基准报告](docs/PERFORMANCE.md)。
   - **极速增量热更新**：已安装 `v1.1.1+` 的用户可在软件内点击「检查更新」，走约 **210 KB** 增量补丁秒级升级（含 SHA-256 校验、HTTP Range 断点续传与兼容兜底）；内置单实例唤醒与公告栏（同步 `ANNOUNCEMENTS.md` 与 GitHub Releases）。

5. **离席驻守开关 + 9 大手机 / IM 推送渠道**
   - 主控制台 & 系统托盘提供 **「开启驻守（推手机）」** 开关：在电脑前不打扰手机，离席开启驻守后自动推送手机。
   - 电脑端：三档内置科幻警报音效（可自定义 WAV）+ Windows SAPI 中文语音播报。
   - 手机 / IM 推送（内置系统代理兼容与直连自动降级，均带一键测试）：
     1. **Bark**（iOS 专用，支持自定义铃声与 `critical` 穿透静音强提醒）
     2. **ntfy**（安卓推荐，免注册、不依赖谷歌服务、支持 5 级高优先级强提醒与自建服务器）
     3. **Discord Webhook**
     4. **Telegram Bot**
     5. **PushPlus**（微信推送）
     6. **飞书群机器人**（支持加签）
     7. **钉钉群机器人**（支持加签）
     8. **企业微信群机器人**
     9. **QQ 机器人（OneBot v11 HTTP / NapCat）**

6. **开放式 Mod 扩展中心（API v1.0）**
   - 支持外部 `mods/` 目录热加载（单文件 `.py` / 插件包文件夹 / 一键导入 `.zip`），热重载时自动替换已更新的独立标签页；开放 `Gamelogs` 战斗日志、聊天频道、本地视觉、星图 HUD 与抓帧/OCR 工具箱接口，详见 [docs/MOD_DEVELOPMENT.md](docs/MOD_DEVELOPMENT.md)。
   - 内置 3 个开箱即用 Mod：
     - **`bounty_tracker`（赏金统计）**：多角色刷怪赏金统计、ESS 暂存、ISK 时薪与趋势图悬浮窗。
     - **`combat_guard`（战斗守护）**：被反跳 / 掉盾 / 势力怪预警与赏金 ISK/h 统计（支持默认忽略 NPC 扰频与中文「星币」识别）。
     - **`keyword_watch.py`（关键词与 OCR 监控）**：聊天关键词及自定义框选区域 OCR 触发提醒。

---

## 快速安装与启动

### 方式一：直接使用安装包（推荐）
前往 [GitHub Releases](https://github.com/Aliww2468/eve-sentinel/releases) 下载最新全量中文安装向导 **`EVE-Sentinel-Setup-v1.3.0.exe`** 安装即可；已安装 `v1.1.1+` 的用户直接在软件内点击「检查更新」，即可通过约 210 KB 增量热补丁秒级升级。

### 方式二：从源码运行（Windows 10 / 11 + Python 3.11+）

```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
```

直接双击 `start.bat`（无黑框后台启动），或在终端运行：

```powershell
.\.venv\Scripts\python.exe run.py
```

### 首次配置
1. **勾选联盟频道**：首次启动可跟随新手引导自动检测 `Chatlogs` 路径（也可在「日志与声音」页手动点击「自动检测」），勾选你的联盟 Intel 频道。
2. **配置 Local 监控**：建议在 EVE 本地频道右上角勾选「**显示紧凑成员列表**」，在「本地识别」页新增监控区，选择真实 EVE 客户端窗口并框选成员区与顶部人数栏（可按需调整「最小可信度」）。
3. **配置手机推送**：在「推送」页启用 Bark（iOS）/ ntfy（安卓）或其他通道并点击「发送测试消息」，需要离席时在主控制台开启「驻守」。
4. 点击右上角「**保存并应用全部设置**」。

---

## 近期版本亮点

完整更新记录请查看 [ANNOUNCEMENTS.md](ANNOUNCEMENTS.md) 或 [GitHub Releases](https://github.com/Aliww2468/eve-sentinel/releases)。

| 版本 | 核心更新 |
| :--- | :--- |
| **v1.3.0** | 全界面焕新（顶栏/工具栏瘦身、短页签、纯 `QPainter` 矢量图标、9 套主题语义配色、通用设置 5 分组统一保存）与星图/Local 视觉深度性能优化（重绘面积 3.9%、隐藏释放 0 MiB 缓存） |
| **v1.2.6** | 本地视觉红/橙名角色名 OCR 去重（字形缓存 + 单字抖动容忍）与防切界面误重置宽限，过门自动清空 |
| **v1.2.5** | 双通道「同红名只响应一次」开关（`dedup_hostile_once`）、标签页拖拽排序与右键重置、Mod 热重载自动替换旧标签页 |
| **v1.2.4** | 按窗口类名（`trinityWindow` / `triuiScreen`）过滤 EVE-O Preview 缩略图与 Overlay 干扰项 |
| **v1.2.3** | 本地视觉 3 道防太空透光过滤 + 0–100% 识别可信度评分（`min_confidence` 默认 `65%`） |
| **v1.2.2** | 全局滚轮防误改设置、暂停监控全方位醒目警示与可选 5 分钟超时提醒 |
| **v1.2.1** | Chatlogs 智能定位防呆、Local 新建区默认仅开红名、新增内置 `bounty_tracker` Mod |
| **v1.2.0** | 主窗口内嵌 4 步黑底白光新手引导 + 5 步聚光灯导览、新增 3 套护眼曜石流光主题 |
| **v1.1.1** | ~190 KB 极速增量热补丁、单实例唤醒与消除退出残留进程 |

---

## 更新星图与中文译名数据（可选）

```powershell
# 重新拉取最新 EVE SDE 星图拓扑
.\.venv\Scripts\python.exe scripts\build_starmap.py

# 拉取官方简体中文星系与星域译名（仅增量读取 SDE JSONL）
.\.venv\Scripts\python.exe scripts\fetch_zh_names.py

# 重新拉取 65 个星域的 SMT 规整布局
.\.venv\Scripts\python.exe scripts\fetch_smt_layouts.py
```

## 运行单元测试

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```
