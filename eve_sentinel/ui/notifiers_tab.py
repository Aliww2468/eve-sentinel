"""Multi-channel mobile/IM notification configuration tab."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..config import (
    BarkConfig,
    DingTalkConfig,
    DiscordConfig,
    FeishuConfig,
    NotifiersConfig,
    NtfyConfig,
    PushPlusConfig,
    QQOneBotConfig,
    TelegramConfig,
    WeComConfig,
)
from ..core.controller import SentinelController
from ..notifiers.providers import NotifyResult
from .styles import set_tone

SEVERITY_ITEMS = [
    ("仅紧急 (本地进敌 / 0跳)", "critical"),
    ("高危及以上 (≤警戒跳数 + 本地)", "high"),
    ("关注及以上 (含观察跳数)", "medium"),
    ("全部事件 (含清场与信息)", "info"),
]


def _make_severity_combo(current: str) -> QComboBox:
    combo = QComboBox()
    sel = 1
    for i, (label, val) in enumerate(SEVERITY_ITEMS):
        combo.addItem(label, val)
        if val == current:
            sel = i
    combo.setCurrentIndex(sel)
    return combo


class NotifiersTab(QWidget):
    """Configuration cards for Bark, Discord, Telegram, PushPlus, Feishu, DingTalk, WeCom, QQ."""

    test_finished = Signal(str, object)  # provider_key, NotifyResult

    def __init__(self, controller: SentinelController) -> None:
        super().__init__()
        self._controller = controller
        self._status_labels: dict[str, QLabel] = {}
        self.test_finished.connect(self._on_test_result_ui)
        self._build_ui(controller.config.notifiers)

    def _build_ui(self, cfg: NotifiersConfig) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)

        hint = QLabel(
            "可同时启用多个手机推送渠道。填完参数后可直接点各卡片里的「发送测试」，"
            "确认手机收到提醒后再点窗口右上角「保存并应用全部设置」。"
        )
        set_tone(hint, "muted")
        hint.setStyleSheet("padding-bottom: 4px;")
        hint.setWordWrap(True)
        outer.addWidget(hint)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setSpacing(12)

        # 1. Bark
        bark_box = self._make_card("Bark（iOS 专用 · 支持穿透静音强提醒）", "bark")
        bf = bark_box.layout()
        assert isinstance(bf, QFormLayout)
        self.bark_en = QCheckBox("启用 Bark 推送")
        self.bark_en.setChecked(cfg.bark.enabled)
        bf.addRow(self.bark_en)
        self.bark_server = QLineEdit(cfg.bark.server_url)
        self.bark_key = QLineEdit(cfg.bark.device_key)
        self.bark_key.setPlaceholderText("从 Bark App 复制的 Device Key（仅填写 Key 部分）")
        self.bark_sound = QLineEdit(cfg.bark.sound)
        self.bark_group = QLineEdit(cfg.bark.group)
        self.bark_level_crit = QComboBox()
        self.bark_level_crit.addItems(["critical", "timeSensitive", "active"])
        self.bark_level_crit.setCurrentText(cfg.bark.level_critical)
        self.bark_vol = QSpinBox()
        self.bark_vol.setRange(1, 10)
        self.bark_vol.setValue(cfg.bark.volume)
        self.bark_min = _make_severity_combo(cfg.bark.min_severity)
        bf.addRow("服务器地址：", self.bark_server)
        bf.addRow("Device Key：", self.bark_key)
        bf.addRow("铃声名称：", self.bark_sound)
        bf.addRow("通知分组：", self.bark_group)
        bf.addRow("紧急提醒级别：", self.bark_level_crit)
        bf.addRow("紧急音量 (1-10)：", self.bark_vol)
        bf.addRow("最低推送级别：", self.bark_min)
        layout.addWidget(bark_box)

        # 2. ntfy (Android native Bark alternative — no registration, works with or without GMS)
        ntfy_box = self._make_card("ntfy（安卓推荐 · 免注册 / 支持高优先级强提醒）", "ntfy")
        nf = ntfy_box.layout()
        assert isinstance(nf, QFormLayout)
        self.ntfy_en = QCheckBox("启用 ntfy 安卓推送")
        self.ntfy_en.setChecked(cfg.ntfy.enabled)
        nf.addRow(self.ntfy_en)
        self.ntfy_server = QLineEdit(cfg.ntfy.server_url)
        self.ntfy_server.setPlaceholderText("默认 https://ntfy.sh（也可填自建 ntfy 服务器地址）")
        self.ntfy_topic = QLineEdit(cfg.ntfy.topic)
        self.ntfy_topic.setPlaceholderText("自定义私密主题名（如 eve-sentinel-你的随机后缀），手机 ntfy App 订阅同名主题")
        self.ntfy_token = QLineEdit(cfg.ntfy.token)
        self.ntfy_token.setEchoMode(QLineEdit.EchoMode.Password)
        self.ntfy_token.setPlaceholderText("可选：Bearer Token（tk_...）或 用户名:密码（公开 ntfy.sh 留空即可）")
        self.ntfy_prio_crit = QSpinBox()
        self.ntfy_prio_crit.setRange(1, 5)
        self.ntfy_prio_crit.setValue(max(1, min(5, int(cfg.ntfy.priority_critical))))
        self.ntfy_prio_crit.setToolTip("5 = 最高紧急（持续响铃+震动，类似 Bark 强提醒）；4 = 高；3 = 默认")
        self.ntfy_min = _make_severity_combo(cfg.ntfy.min_severity)
        nf.addRow("服务器地址：", self.ntfy_server)
        nf.addRow("订阅主题 (Topic)：", self.ntfy_topic)
        nf.addRow("访问令牌 (可选)：", self.ntfy_token)
        nf.addRow("紧急优先级 (1-5)：", self.ntfy_prio_crit)
        nf.addRow("最低推送级别：", self.ntfy_min)
        ntfy_tip = QLabel(
            "安卓使用：安装 ntfy App（Play / F-Droid / GitHub 均可，无需谷歌服务），点「+」订阅与上方相同的 Topic 即可实时接收。"
        )
        set_tone(ntfy_tip, "muted")
        ntfy_tip.setStyleSheet("font-size: 12px;")
        ntfy_tip.setWordWrap(True)
        nf.addRow(ntfy_tip)
        layout.addWidget(ntfy_box)

        # 3. Discord
        dc_box = self._make_card("Discord Webhook", "discord")
        df = dc_box.layout()
        assert isinstance(df, QFormLayout)
        self.dc_en = QCheckBox("启用 Discord Webhook")
        self.dc_en.setChecked(cfg.discord.enabled)
        df.addRow(self.dc_en)
        self.dc_url = QLineEdit(cfg.discord.webhook_url)
        self.dc_url.setPlaceholderText("https://discord.com/api/webhooks/...")
        self.dc_mention = QLineEdit(cfg.discord.mention)
        self.dc_mention.setPlaceholderText("可选，如 @here 或 <@你的用户ID>")
        self.dc_min = _make_severity_combo(cfg.discord.min_severity)
        df.addRow("Webhook URL：", self.dc_url)
        df.addRow("提醒 @提及：", self.dc_mention)
        df.addRow("最低推送级别：", self.dc_min)
        layout.addWidget(dc_box)

        # 3. Telegram
        tg_box = self._make_card("Telegram Bot", "telegram")
        tf = tg_box.layout()
        assert isinstance(tf, QFormLayout)
        self.tg_en = QCheckBox("启用 Telegram Bot 推送")
        self.tg_en.setChecked(cfg.telegram.enabled)
        tf.addRow(self.tg_en)
        self.tg_token = QLineEdit(cfg.telegram.bot_token)
        self.tg_token.setEchoMode(QLineEdit.EchoMode.Password)
        self.tg_chat_id = QLineEdit(cfg.telegram.chat_id)
        self.tg_api = QLineEdit(cfg.telegram.api_base)
        self.tg_min = _make_severity_combo(cfg.telegram.min_severity)
        tf.addRow("Bot Token：", self.tg_token)
        tf.addRow("Chat ID：", self.tg_chat_id)
        tf.addRow("API 地址：", self.tg_api)
        tf.addRow("最低推送级别：", self.tg_min)
        layout.addWidget(tg_box)

        # 4. PushPlus
        pp_box = self._make_card("PushPlus（微信推送）", "pushplus")
        pf = pp_box.layout()
        assert isinstance(pf, QFormLayout)
        self.pp_en = QCheckBox("启用 PushPlus 推送")
        self.pp_en.setChecked(cfg.pushplus.enabled)
        pf.addRow(self.pp_en)
        self.pp_token = QLineEdit(cfg.pushplus.token)
        self.pp_token.setEchoMode(QLineEdit.EchoMode.Password)
        self.pp_topic = QLineEdit(cfg.pushplus.topic)
        self.pp_topic.setPlaceholderText("可选群组编码，留空发给自己")
        self.pp_channel = QComboBox()
        self.pp_channel.addItems(["wechat", "webhook", "cp", "mail"])
        self.pp_channel.setCurrentText(cfg.pushplus.channel)
        self.pp_min = _make_severity_combo(cfg.pushplus.min_severity)
        pf.addRow("Token：", self.pp_token)
        pf.addRow("群组编码 Topic：", self.pp_topic)
        pf.addRow("发送渠道：", self.pp_channel)
        pf.addRow("最低推送级别：", self.pp_min)
        layout.addWidget(pp_box)

        # 5. Feishu
        fs_box = self._make_card("飞书群机器人 Webhook", "feishu")
        ff = fs_box.layout()
        assert isinstance(ff, QFormLayout)
        self.fs_en = QCheckBox("启用飞书机器人")
        self.fs_en.setChecked(cfg.feishu.enabled)
        ff.addRow(self.fs_en)
        self.fs_url = QLineEdit(cfg.feishu.webhook_url)
        self.fs_secret = QLineEdit(cfg.feishu.secret)
        self.fs_secret.setEchoMode(QLineEdit.EchoMode.Password)
        self.fs_secret.setPlaceholderText("如开启签名校验请填密钥，未开启留空")
        self.fs_min = _make_severity_combo(cfg.feishu.min_severity)
        ff.addRow("Webhook URL：", self.fs_url)
        ff.addRow("签名 Secret：", self.fs_secret)
        ff.addRow("最低推送级别：", self.fs_min)
        layout.addWidget(fs_box)

        # 6. DingTalk
        dt_box = self._make_card("钉钉群机器人 Webhook", "dingtalk")
        dtf = dt_box.layout()
        assert isinstance(dtf, QFormLayout)
        self.dt_en = QCheckBox("启用钉钉机器人")
        self.dt_en.setChecked(cfg.dingtalk.enabled)
        dtf.addRow(self.dt_en)
        self.dt_url = QLineEdit(cfg.dingtalk.webhook_url)
        self.dt_secret = QLineEdit(cfg.dingtalk.secret)
        self.dt_secret.setEchoMode(QLineEdit.EchoMode.Password)
        self.dt_secret.setPlaceholderText("如选择加签安全设置，填 SEC... 密钥")
        self.dt_min = _make_severity_combo(cfg.dingtalk.min_severity)
        dtf.addRow("Webhook URL：", self.dt_url)
        dtf.addRow("加签 Secret：", self.dt_secret)
        dtf.addRow("最低推送级别：", self.dt_min)
        layout.addWidget(dt_box)

        # 7. WeCom
        wc_box = self._make_card("企业微信群机器人 Webhook", "wecom")
        wcf = wc_box.layout()
        assert isinstance(wcf, QFormLayout)
        self.wc_en = QCheckBox("启用企业微信机器人")
        self.wc_en.setChecked(cfg.wecom.enabled)
        wcf.addRow(self.wc_en)
        self.wc_url = QLineEdit(cfg.wecom.webhook_url)
        self.wc_min = _make_severity_combo(cfg.wecom.min_severity)
        wcf.addRow("Webhook URL：", self.wc_url)
        wcf.addRow("最低推送级别：", self.wc_min)
        layout.addWidget(wc_box)

        # 8. QQ OneBot v11
        qq_box = self._make_card("QQ 机器人（OneBot v11 HTTP / NapCat）", "qq_onebot")
        qqf = qq_box.layout()
        assert isinstance(qqf, QFormLayout)
        self.qq_en = QCheckBox("启用 QQ OneBot HTTP 推送")
        self.qq_en.setChecked(cfg.qq_onebot.enabled)
        qqf.addRow(self.qq_en)
        self.qq_base = QLineEdit(cfg.qq_onebot.api_base)
        self.qq_token = QLineEdit(cfg.qq_onebot.access_token)
        self.qq_token.setEchoMode(QLineEdit.EchoMode.Password)
        self.qq_type = QComboBox()
        self.qq_type.addItem("私聊好友 (send_private_msg)", "private")
        self.qq_type.addItem("群聊消息 (send_group_msg)", "group")
        self.qq_type.setCurrentIndex(1 if cfg.qq_onebot.target_type == "group" else 0)
        self.qq_target = QLineEdit(cfg.qq_onebot.target_id)
        self.qq_target.setPlaceholderText("目标 QQ 号或群号（纯数字）")
        self.qq_min = _make_severity_combo(cfg.qq_onebot.min_severity)
        qqf.addRow("OneBot HTTP 地址：", self.qq_base)
        qqf.addRow("Access Token：", self.qq_token)
        qqf.addRow("发送方式：", self.qq_type)
        qqf.addRow("目标 QQ / 群号：", self.qq_target)
        qqf.addRow("最低推送级别：", self.qq_min)
        layout.addWidget(qq_box)

        layout.addStretch()
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

    def _make_card(self, title: str, provider_key: str) -> QGroupBox:
        box = QGroupBox(title)
        form = QFormLayout(box)
        row = QHBoxLayout()
        btn = QPushButton("发送测试消息")
        btn.clicked.connect(lambda: self._send_test(provider_key))
        lbl = QLabel("")
        set_tone(lbl, "muted")
        self._status_labels[provider_key] = lbl
        row.addWidget(btn)
        row.addWidget(lbl, 1)
        form.addRow("连通测试：", row)
        return box

    def collect_config(self) -> NotifiersConfig:
        return NotifiersConfig(
            bark=BarkConfig(
                enabled=self.bark_en.isChecked(),
                server_url=self.bark_server.text().strip() or "https://api.day.app",
                device_key=self.bark_key.text().strip(),
                sound=self.bark_sound.text().strip(),
                group=self.bark_group.text().strip() or "EVE Sentinel",
                level_critical=self.bark_level_crit.currentText(),
                level_high="timeSensitive",
                volume=self.bark_vol.value(),
                min_severity=self.bark_min.currentData(),
            ),
            ntfy=NtfyConfig(
                enabled=self.ntfy_en.isChecked(),
                server_url=self.ntfy_server.text().strip() or "https://ntfy.sh",
                topic=self.ntfy_topic.text().strip(),
                token=self.ntfy_token.text().strip(),
                priority_critical=self.ntfy_prio_crit.value(),
                priority_high=4,
                min_severity=self.ntfy_min.currentData(),
            ),
            discord=DiscordConfig(
                enabled=self.dc_en.isChecked(),
                webhook_url=self.dc_url.text().strip(),
                mention=self.dc_mention.text().strip(),
                min_severity=self.dc_min.currentData(),
            ),
            telegram=TelegramConfig(
                enabled=self.tg_en.isChecked(),
                bot_token=self.tg_token.text().strip(),
                chat_id=self.tg_chat_id.text().strip(),
                api_base=self.tg_api.text().strip() or "https://api.telegram.org",
                min_severity=self.tg_min.currentData(),
            ),
            pushplus=PushPlusConfig(
                enabled=self.pp_en.isChecked(),
                token=self.pp_token.text().strip(),
                topic=self.pp_topic.text().strip(),
                channel=self.pp_channel.currentText(),
                min_severity=self.pp_min.currentData(),
            ),
            feishu=FeishuConfig(
                enabled=self.fs_en.isChecked(),
                webhook_url=self.fs_url.text().strip(),
                secret=self.fs_secret.text().strip(),
                min_severity=self.fs_min.currentData(),
            ),
            dingtalk=DingTalkConfig(
                enabled=self.dt_en.isChecked(),
                webhook_url=self.dt_url.text().strip(),
                secret=self.dt_secret.text().strip(),
                min_severity=self.dt_min.currentData(),
            ),
            wecom=WeComConfig(
                enabled=self.wc_en.isChecked(),
                webhook_url=self.wc_url.text().strip(),
                min_severity=self.wc_min.currentData(),
            ),
            qq_onebot=QQOneBotConfig(
                enabled=self.qq_en.isChecked(),
                api_base=self.qq_base.text().strip() or "http://127.0.0.1:3001",
                access_token=self.qq_token.text().strip(),
                target_type=self.qq_type.currentData(),
                target_id=self.qq_target.text().strip(),
                min_severity=self.qq_min.currentData(),
            ),
        )

    def sync_from_config(self, cfg: NotifiersConfig) -> None:
        """Refresh UI widgets from an updated NotifiersConfig without recreating the tab."""
        self.bark_en.setChecked(cfg.bark.enabled)
        self.bark_server.setText(cfg.bark.server_url)
        self.bark_key.setText(cfg.bark.device_key)
        self.bark_sound.setText(cfg.bark.sound)
        self.bark_group.setText(cfg.bark.group)
        self.bark_level_crit.setCurrentText(cfg.bark.level_critical)
        self.bark_vol.setValue(cfg.bark.volume)
        idx_b = self.bark_min.findData(cfg.bark.min_severity)
        if idx_b >= 0:
            self.bark_min.setCurrentIndex(idx_b)

        self.ntfy_en.setChecked(cfg.ntfy.enabled)
        self.ntfy_server.setText(cfg.ntfy.server_url)
        self.ntfy_topic.setText(cfg.ntfy.topic)
        self.ntfy_token.setText(cfg.ntfy.token)
        self.ntfy_prio_crit.setValue(max(1, min(5, int(cfg.ntfy.priority_critical))))
        idx_n = self.ntfy_min.findData(cfg.ntfy.min_severity)
        if idx_n >= 0:
            self.ntfy_min.setCurrentIndex(idx_n)

        self.dc_en.setChecked(cfg.discord.enabled)
        self.dc_url.setText(cfg.discord.webhook_url)
        self.dc_mention.setText(cfg.discord.mention)
        self.tg_en.setChecked(cfg.telegram.enabled)
        self.tg_token.setText(cfg.telegram.bot_token)
        self.tg_chat_id.setText(cfg.telegram.chat_id)
        self.tg_api.setText(cfg.telegram.api_base)
        self.pp_en.setChecked(cfg.pushplus.enabled)
        self.pp_token.setText(cfg.pushplus.token)
        self.pp_topic.setText(cfg.pushplus.topic)
        self.pp_channel.setCurrentText(cfg.pushplus.channel)
        self.fs_en.setChecked(cfg.feishu.enabled)
        self.fs_url.setText(cfg.feishu.webhook_url)
        self.fs_secret.setText(cfg.feishu.secret)
        self.dt_en.setChecked(cfg.dingtalk.enabled)
        self.dt_url.setText(cfg.dingtalk.webhook_url)
        self.dt_secret.setText(cfg.dingtalk.secret)
        self.wc_en.setChecked(cfg.wecom.enabled)
        self.wc_url.setText(cfg.wecom.webhook_url)
        self.qq_en.setChecked(cfg.qq_onebot.enabled)
        self.qq_base.setText(cfg.qq_onebot.api_base)
        self.qq_token.setText(cfg.qq_onebot.access_token)
        self.qq_target.setText(cfg.qq_onebot.target_id)

    def _send_test(self, provider_key: str) -> None:
        lbl = self._status_labels.get(provider_key)
        if lbl:
            set_tone(lbl, "info")
            lbl.setText("正在发送测试消息...")
        cfg = self.collect_config()
        self._controller.test_notifier(
            provider_key,
            cfg_override=cfg,
            callback=lambda res: self.test_finished.emit(provider_key, res),
        )

    def _on_test_result_ui(self, provider_key: str, res: NotifyResult) -> None:
        lbl = self._status_labels.get(provider_key)
        if not lbl:
            return
        if res.ok:
            set_tone(lbl, "success", strong=True)
            lbl.setText(f"✓ {res.detail}")
        else:
            set_tone(lbl, "danger")
            lbl.setText(f"✗ {res.detail}")
