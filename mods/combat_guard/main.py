"""Official Example Mod: EVE Gamelogs combat alert (scramble / low shield / officer) & ISK/h HUD."""

from __future__ import annotations

import re
import time

from eve_sentinel.mods import AlertSeverity, ModContext, SentinelMod, SettingField

SCRAMBLE_RE = re.compile(
    r"(跃迁扰频|跃迁扰断|反跳|warp\s+scrambl|warp\s+disrupt)", re.IGNORECASE
)
DAMAGE_WARN_RE = re.compile(
    r"(护盾.*(?:不足|危急|低)|装甲.*(?:受损|不足|危急)|结构.*受损|shield.*below|armor.*below|hull.*below)",
    re.IGNORECASE,
)
ISK_RE = re.compile(r"([\d,]+(?:\.\d+)?)\s*ISK", re.IGNORECASE)


class CombatGuardMod(SentinelMod):
    SETTINGS_SCHEMA = [
        SettingField("alert_scramble", "被反跳/扰频时紧急告警", "bool", True),
        SettingField("alert_damage_warn", "护盾/装甲/结构危急提醒", "bool", True),
        SettingField("track_bounty_hud", "在星图左上角显示本次赏金统计", "bool", True),
        SettingField(
            "special_npc_keywords",
            "势力/官员怪关键词（每行一个）",
            "text",
            "恐惧古斯塔斯\nDread Guristas\n统御\nDomination\n暗血\nDark Blood\n真萨沙\nTrue Sansha\n暗影天蛇\nShadow Serpentis",
        ),
        SettingField("cooldown_sec", "同类告警防刷屏冷却", "int", 15, min_val=3, max_val=120, suffix=" 秒"),
    ]

    def __init__(self) -> None:
        self._start_mono = time.monotonic()
        self._total_isk = 0.0
        self._bounty_ticks = 0

    def on_load(self, ctx: ModContext) -> None:
        self._start_mono = time.monotonic()
        self._total_isk = 0.0
        self._bounty_ticks = 0
        self._refresh_hud(ctx)
        ctx.log("战斗日志守护已就绪（仅监控启动后新产生的 Gamelogs 记录）")

    def on_settings_changed(self, ctx: ModContext, settings: dict) -> None:
        self._refresh_hud(ctx)

    def _refresh_hud(self, ctx: ModContext) -> None:
        cfg = ctx.get_settings()
        if not cfg.get("track_bounty_hud", True):
            ctx.clear_hud_line("bounty")
            return
        elapsed_h = max(1.0 / 60.0, (time.monotonic() - self._start_mono) / 3600.0)
        isk_m = self._total_isk / 1_000_000.0
        rate_m = isk_m / elapsed_h if self._bounty_ticks > 0 else 0.0
        ctx.set_hud_line(
            "bounty",
            f"💰 刷怪赏金：{isk_m:.1f}M ISK（{rate_m:.1f}M/h · {self._bounty_ticks}跳）",
            "#fbbf24",
        )

    def on_gamelog(self, ctx: ModContext, entry) -> None:
        cfg = ctx.get_settings()
        cd = float(cfg.get("cooldown_sec", 15))
        txt = entry.clean_text

        # 1. Bounty tracking
        if entry.category == "bounty" or "赏金" in txt or "bounty" in txt.lower():
            m = ISK_RE.search(txt)
            if m:
                try:
                    val = float(m.group(1).replace(",", ""))
                    if val > 0:
                        self._total_isk += val
                        self._bounty_ticks += 1
                        self._refresh_hud(ctx)
                except ValueError:
                    pass

        # 2. Warp scramble / disrupt emergency alert
        if cfg.get("alert_scramble", True) and SCRAMBLE_RE.search(txt):
            ctx.emit_alert(
                title=f"[战斗守护] {entry.character_name} 遭到跃迁扰断/反跳！",
                message=txt,
                severity=AlertSeverity.CRITICAL,
                tts_text=f"紧急警报，{entry.character_name} 遭到反跳，请立刻查看游戏！",
                cooldown_key=f"scram:{entry.character_id}",
                cooldown_sec=cd,
            )
            ctx.log(f"触发反跳告警：{txt}")
            return

        # 3. Shield / Armor / Hull warning
        if cfg.get("alert_damage_warn", True) and DAMAGE_WARN_RE.search(txt):
            ctx.emit_alert(
                title=f"[战斗守护] {entry.character_name} 船体防御告警",
                message=txt,
                severity=AlertSeverity.HIGH,
                tts_text=f"注意，{entry.character_name} 防御告警",
                cooldown_key=f"dmg:{entry.character_id}",
                cooldown_sec=cd,
            )
            return

        # 4. Special faction / officer NPC detection
        raw_kws = str(cfg.get("special_npc_keywords") or "")
        for kw in (line.strip() for line in raw_kws.splitlines() if line.strip()):
            if kw.lower() in txt.lower():
                ctx.emit_alert(
                    title=f"[势力/官员怪] {entry.character_name} 遭遇 {kw}！",
                    message=txt,
                    severity=AlertSeverity.HIGH,
                    tts_text=f"发现特殊目标，{kw}",
                    cooldown_key=f"npc:{kw.lower()}",
                    cooldown_sec=60,
                )
                ctx.log(f"命中势力/官员怪关键词 [{kw}]：{txt}")
                break
