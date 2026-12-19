# EVE-Sentinel Mod 开发指南（API v1.0）

EVE-Sentinel 原生支持外部 Python Mod 热加载（源码模式和打包后的 EXE 安装版均可直接复用内置的 `PySide6`、`cv2`、`numpy`、`mss`、`RapidOCR`、`httpx`，朋友无需单独安装 Python 环境）。

## 1. Mod 放哪里？

在软件顶部切换至 **「🧩 Mod 扩展中心」**，点击 **「打开 mods/ 目录」**：
- **源码运行**：`<项目目录>/mods/`
- **EXE 安装版**：`%APPDATA%\EVE-Sentinel\mods\`（便携版为 `<EXE目录>\mods\`）

支持 **3 种接入方式**：
1. **单文件脚本**：直接放一个 `my_mod.py` 进 `mods/`（顶层写 `MOD_META = {...}`）。
2. **文件夹插件包**：`mods/<mod_id>/mod.json` + `main.py`（可拆多文件、带图片/音效）。
3. **一键导入 `.zip`**：在「Mod 扩展中心」点 **「导入 .zip Mod 包」** 即可解压识别。

---

## 2. 30 秒写一个最小单文件 Mod

在 `mods/hello_mod.py` 写入：

```python
from eve_sentinel.mods import AlertSeverity, ModContext, SentinelMod, SettingField

MOD_META = {
    "id": "hello_mod",
    "name": "我的第一个检测 Mod",
    "version": "1.0.0",
    "author": "Pilot",
    "description": "监听聊天或战斗日志，触发告警并在星图显示状态",
    "tags": ["示例"],
}

class HelloMod(SentinelMod):
    SETTINGS_SCHEMA = [
        SettingField("target_word", "触发关键词", "str", "官员"),
        SettingField("watch_rect", "屏幕检测区域", "rect", None),
    ]

    def on_load(self, ctx: ModContext) -> None:
        ctx.set_hud_line("hello", "🧩 HelloMod 已就绪", "#a78bfa")
        ctx.log("Mod 启动完成！")

    def on_gamelog(self, ctx: ModContext, entry) -> None:
        word = str(ctx.get_settings().get("target_word") or "")
        if word and word in entry.clean_text:
            ctx.emit_alert(
                title=f"发现目标：{word}",
                message=entry.clean_text,
                severity=AlertSeverity.HIGH,
                tts_text=f"发现 {word}",
                cooldown_key="word",
                cooldown_sec=15,
            )
```

保存后在软件里点 **「刷新 / 扫描目录」→ 勾选「启用此 Mod」** 即可运行；改完代码点 **「热重载」** 秒生效！

---

## 3. 完整可用事件与工具箱（`ModContext`）

### 3.1 事件钩子（覆写 `SentinelMod` 方法或 `@ctx.on("事件名")` 均可）

| 钩子方法 | `@ctx.on(...)` | 参数 | 用途 |
| :--- | :--- | :--- | :--- |
| `on_chat_message` | `"chat"` | `(ctx, msg: ChatMessage)` | 监听聊天频道消息（`msg.channel` / `msg.speaker` / `msg.text`） |
| `on_gamelog` | `"gamelog"` | `(ctx, entry: GamelogEntry)` | 监听 EVE 战斗/提示/赏金/挖矿日志（仅在有 Mod 订阅时自动启动，0 额外空转） |
| `on_vision_snapshot` | `"vision"` | `(ctx, zone, snapshot)` | 每次本地 Local 视觉检测快照 |
| `on_location_changed` | `"location"` | `(ctx, locations)` | 任意角色过门/位置更新 |
| `on_alert` | `"alert"` | `(ctx, event)` | 拦截、修改或静默（`return False`）主程序告警 |
| `on_start` / `on_stop` | `"start"` / `"stop"` | `(ctx)` | 主程序启动/暂停监控时触发 |

### 3.2 画面捕捉、颜色检测与 OCR 工具箱（`ctx.vision`）

- `ctx.vision.list_eve_windows()` — 枚举全部 EVE 游戏窗口
- `ctx.vision.capture_window(title_pattern="EVE", rect=None)` — 后台抓取 EVE 窗口（被遮挡也可抓，返回 OpenCV BGR）
- `ctx.vision.capture_screen(rect)` — 抓取屏幕固定矩形（配合 `SettingField(..., "rect")` 框选）
- `ctx.vision.ocr_text(bgr)` — 调用内置单线程 RapidOCR 识别任意中英文截图文字
- `ctx.vision.color_ratio(bgr, hsv_low, hsv_high)` — 统计指定 HSV 颜色像素占比（0.0~1.0，适合血条/货柜条/红怪）
- `ctx.vision.match_template(bgr, template_bgr)` — OpenCV 模板匹配（返回 `(相似度, (x, y))`）

### 3.3 定时器、告警、星图 HUD 与自由 UI

- **定时轮询**：`tid = ctx.add_timer(interval_ms, callback)`（Mod 卸载时自动销毁，不会泄漏）
- **发完整告警**：`ctx.emit_alert(title, message, severity="high", system_name="Jita", tts_text="...", cooldown_key="...", cooldown_sec=15)`（自动联动星图高亮、时间线、警报音、TTS、离席驻守手机推送！）
- **独立语音/音效**：`ctx.speak("自定义播报")` / `ctx.play_sound("critical", wav_path="...")`
- **星图左上角 HUD**：`ctx.set_hud_line("my_key", "📦 矿舱 85%", "#34d399")` / `ctx.clear_hud_line("my_key")`
- **访问星图与位置**：`ctx.starmap`（查 8490 星系/跳数/中英文名）、`ctx.get_locations()`
- **自由 Qt 界面**：
  - 声明 `SETTINGS_SCHEMA` 自动生成设置表单（支持 `bool` / `str` / `text` / `int` / `float` / `select` / `rect`）。
  - 覆写 `create_settings_widget(ctx, parent) -> QWidget` 接管右侧配置区。
  - 覆写 `create_tab_widget(ctx, parent) -> QWidget` 直接在主窗口新增一个独立标签页！

## 4. 内置参考示例

- [mods/combat_guard/main.py](../mods/combat_guard/main.py) — 文件夹 Mod：Gamelogs 防反跳/防御告警 + 势力怪提醒 + 赏金 ISK/h 星图 HUD
- [mods/keyword_watch.py](../mods/keyword_watch.py) — 单文件 Mod：聊天关键词/黑名单 + 框选区域定时 OCR 监控
- [mods/bounty_tracker/](../mods/bounty_tracker/main.py) — 多文件 Mod：全角色赏金统计 + 置顶悬浮窗（`QWidget` 自由窗口）+ ESS 比例折算 + 主窗口标签页（`create_tab_widget`）+ 日/周/总计持久化。与 `combat_guard` 的赏金 HUD 功能重叠，建议二选一。
