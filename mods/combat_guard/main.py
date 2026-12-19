"""Official Example Mod: EVE Gamelogs combat alert (scramble / low shield / officer) & ISK/h HUD."""

from __future__ import annotations

import re
import time

from eve_sentinel.mods import AlertSeverity, ModContext, SentinelMod, SettingField

SCRAMBLE_RE = re.compile(
    r"(跃迁扰频|跃迁扰断|试图跃迁干扰|反跳|warp\s+scrambl|warp\s+disrupt)", re.IGNORECASE
)
# 中文客户端 NPC 名称带 `*` 后缀，例如「来自 加强型点杀者阿维伊* 试图跃迁扰频 …」
NPC_ATTACKER_RE = re.compile(r"来自\s*\S+?\*\s*试图")
DAMAGE_WARN_RE = re.compile(
    r"(护盾.*(?:不足|危急|低)|装甲.*(?:受损|不足|危急)|结构.*受损|shield.*below|armor.*below|hull.*below)",
    re.IGNORECASE,
)
ISK_RE = re.compile(r"([\d,]+(?:\.\d+)?)\s*(?:ISK|星币)", re.IGNORECASE)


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
        SettingField("ignore_npc_scramble", "忽略 NPC（名称带 * ）的扰频，只对玩家反跳告警", "bool", True),
        SettingField("cooldown_sec", "同类告警防刷屏冷却", "int", 15, min_val=3, max_val=120, suffix=" 秒"),
    ]

    def __init__(self) -> None:
        self._start_mono = time.monotonic()
        self._total_isk = 0.0
        self._bounty_ticks = 0
        self._cfg: dict = {}
        self._kws: list[str] = []

    def _reload_cfg(self, ctx: ModContext) -> None:
        """Cache settings once; reading JSON per gamelog line (200k+/session) is far too slow."""
        self._cfg = ctx.get_settings()
        raw = str(self._cfg.get("special_npc_keywords") or "")
        self._kws = [ln.strip().lower() for ln in raw.splitlines() if ln.strip()]

    def on_load(self, ctx: ModContext) -> None:
        self._start_mono = time.monotonic()
        self._total_isk = 0.0
        self._bounty_ticks = 0
        self._reload_cfg(ctx)
        self._refresh_hud(ctx)
        ctx.log("战斗日志守护已就绪（仅监控启动后新产生的 Gamelogs 记录）")

    def on_settings_changed(self, ctx: ModContext, settings: dict) -> None:
        self._reload_cfg(ctx)
        self._refresh_hud(ctx)

    def _refresh_hud(self, ctx: ModContext) -> None:
        cfg = self._cfg or ctx.get_settings()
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
        cfg = self._cfg or ctx.get_settings()
        cd = float(cfg.get("cooldown_sec", 15))
        txt = entry.clean_text

        # 1. Bounty tracking (zh client reports 星币, en client ISK)
        if entry.category == "bounty":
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
            return

        # 2. Warp scramble / disrupt emergency alert
        if cfg.get("alert_scramble", True) and SCRAMBLE_RE.search(txt):
            if cfg.get("ignore_npc_scramble", True) and NPC_ATTACKER_RE.search(txt):
                return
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
        if not self._kws:
            return
        low = txt.lower()
        for kw in self._kws:
            if kw in low:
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
