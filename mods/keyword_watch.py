"""Single-file Example Mod: Chat blacklist/keywords + optional custom screen-region OCR detector."""

from __future__ import annotations

from eve_sentinel.mods import AlertSeverity, ModContext, SentinelMod, SettingField

MOD_META = {
    "id": "keyword_watch",
    "name": "自定义关键词 & 画面OCR检测（单文件示例）",
    "version": "1.0.0",
    "author": "EVE-Sentinel",
    "description": "演示单文件 .py Mod：同时支持聊天关键词/敌对黑名单提醒，以及框选屏幕区域（如定扫/异常）定时 OCR 文本报警。",
    "tags": ["单文件示例", "关键词", "画面OCR"],
}


class KeywordWatchMod(SentinelMod):
    SETTINGS_SCHEMA = [
        SettingField(
            "chat_keywords",
            "聊天监测关键词 / 黑名单人物（每行一个）",
            "text",
            "诱导\ncyno\n泰坦\nTitan",
        ),
        SettingField("enable_ocr_watch", "启用自定义区域定时 OCR 检测", "bool", False),
        SettingField(
            "ocr_rect",
            "OCR 监控屏幕区域（点击右侧框选）",
            "rect",
            None,
            description="可框选定向扫描(D-Scan)、总览或异常列表区域",
        ),
        SettingField(
            "ocr_keywords",
            "画面出现以下文字即报警（每行一个）",
            "text",
            "核心扫描探针\nCombat Scanner Probe\n短剑级\nSabre",
        ),
        SettingField("ocr_interval_ms", "OCR 检测周期", "int", 2500, min_val=800, max_val=30000, suffix=" ms"),
        SettingField("cooldown_sec", "防刷屏冷却", "int", 20, min_val=3, max_val=300, suffix=" 秒"),
    ]

    def __init__(self) -> None:
        self._timer_id: str | None = None

    def on_load(self, ctx: ModContext) -> None:
        self._sync_timer(ctx)
        ctx.log("自定义关键词 & OCR 检测已启动")

    def on_settings_changed(self, ctx: ModContext, settings: dict) -> None:
        self._sync_timer(ctx)

    def _sync_timer(self, ctx: ModContext) -> None:
        if self._timer_id:
            ctx.remove_timer(self._timer_id)
            self._timer_id = None
        cfg = ctx.get_settings()
        if cfg.get("enable_ocr_watch") and cfg.get("ocr_rect"):
            ms = int(cfg.get("ocr_interval_ms", 2500))
            self._timer_id = ctx.add_timer(ms, lambda: self._scan_ocr(ctx))
            ctx.set_hud_line("ocr", f"🔎 自定义 OCR 监控中 ({ms}ms)", "#38bdf8")
        else:
            ctx.clear_hud_line("ocr")

    def on_chat_message(self, ctx: ModContext, msg) -> None:
        cfg = ctx.get_settings()
        cd = float(cfg.get("cooldown_sec", 20))
        haystack = f"{msg.speaker} {msg.text}".lower()
        for kw in _split_lines(cfg.get("chat_keywords")):
            if kw.lower() in haystack:
                ctx.emit_alert(
                    title=f"[关键词监控] 命中「{kw}」({msg.channel})",
                    message=f"发言人：{msg.speaker}\n内容：{msg.text}",
                    severity=AlertSeverity.HIGH,
                    tts_text=f"关键词监控触发，命中 {kw}",
                    cooldown_key=f"chat:{kw.lower()}",
                    cooldown_sec=cd,
                )
                ctx.log(f"聊天命中 [{kw}]：{msg.speaker} > {msg.text}")
                break

    def _scan_ocr(self, ctx: ModContext) -> None:
        cfg = ctx.get_settings()
        rect = cfg.get("ocr_rect")
        if not rect:
            return
        bgr = ctx.vision.capture_screen(rect)
        if bgr is None:
            return
        text = ctx.vision.ocr_text(bgr)
        if not text:
            return
        low = text.lower()
        cd = float(cfg.get("cooldown_sec", 20))
        for kw in _split_lines(cfg.get("ocr_keywords")):
            if kw.lower() in low:
                ctx.emit_alert(
                    title=f"[画面OCR] 检测到目标文字「{kw}」",
                    message=f"OCR 识别原文：\n{text[:300]}",
                    severity=AlertSeverity.CRITICAL,
                    tts_text=f"画面识别警报，发现 {kw}",
                    cooldown_key=f"ocr:{kw.lower()}",
                    cooldown_sec=cd,
                )
                ctx.log(f"OCR 命中 [{kw}]")
                break


def _split_lines(raw) -> list[str]:
    return [line.strip() for line in str(raw or "").splitlines() if line.strip()]
