"""Multi-channel mobile/IM notification providers for EVE-Sentinel."""

from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import hmac
import time
from typing import Any
from urllib.parse import quote_plus, urlencode
import urllib.request

import httpx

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
from ..models import AlertEvent, AlertSeverity


@dataclass
class NotifyResult:
    provider: str
    ok: bool
    detail: str


def severity_meets_threshold(event_severity: AlertSeverity, min_severity_str: str) -> bool:
    try:
        threshold = AlertSeverity(min_severity_str.lower())
    except ValueError:
        threshold = AlertSeverity.HIGH
    return event_severity.rank >= threshold.rank


def format_plain_text(event: AlertEvent) -> str:
    header = f"【EVE预警 · {event.severity.label_zh}】{event.title}"
    return f"{header}\n时间：{event.format_short_time()}\n{event.message}"


def _severity_color_hex(severity: AlertSeverity) -> int:
    return {
        AlertSeverity.CRITICAL: 0xE53935,
        AlertSeverity.HIGH: 0xFB8C00,
        AlertSeverity.MEDIUM: 0xFDD835,
        AlertSeverity.INFO: 0x29B6F6,
    }[severity]


def _severity_feishu_template(severity: AlertSeverity) -> str:
    return {
        AlertSeverity.CRITICAL: "red",
        AlertSeverity.HIGH: "orange",
        AlertSeverity.MEDIUM: "yellow",
        AlertSeverity.INFO: "blue",
    }[severity]


def send_bark(cfg: BarkConfig, event: AlertEvent, client: httpx.Client) -> NotifyResult:
    if not cfg.device_key.strip():
        return NotifyResult("Bark", False, "未填写 Device Key")

    base = cfg.server_url.strip().rstrip("/") or "https://api.day.app"
    url = f"{base}/{cfg.device_key.strip()}"
    level = (
        cfg.level_critical
        if event.severity == AlertSeverity.CRITICAL
        else cfg.level_high
        if event.severity == AlertSeverity.HIGH
        else "active"
    )
    payload: dict[str, Any] = {
        "title": f"[{event.severity.label_zh}] {event.title}",
        "body": f"{event.message}\n时间：{event.format_short_time()}",
        "group": cfg.group.strip() or "EVE Sentinel",
        "level": level,
    }
    if cfg.sound.strip():
        payload["sound"] = cfg.sound.strip()
    if level == "critical":
        payload["volume"] = max(1, min(10, int(cfg.volume)))

    resp = client.post(url, json=payload)
    if 200 <= resp.status_code < 300:
        try:
            data = resp.json()
            if data.get("code") in (200, None):
                return NotifyResult("Bark", True, "推送成功")
            return NotifyResult("Bark", False, f"API返回: {data.get('message', data)}")
        except Exception:
            return NotifyResult("Bark", True, "推送成功")
    return NotifyResult("Bark", False, f"HTTP {resp.status_code}: {resp.text[:160]}")


def send_ntfy(cfg: NtfyConfig, event: AlertEvent, client: httpx.Client) -> NotifyResult:
    topic = cfg.topic.strip().strip("/")
    if not topic:
        return NotifyResult("ntfy(安卓)", False, "未填写订阅主题 (Topic)")

    base = cfg.server_url.strip().rstrip("/") or "https://ntfy.sh"
    if event.severity == AlertSeverity.CRITICAL:
        priority = max(1, min(5, int(cfg.priority_critical)))
        tags = ["rotating_light", "warning"]
    elif event.severity == AlertSeverity.HIGH:
        priority = max(1, min(5, int(cfg.priority_high)))
        tags = ["warning"]
    else:
        priority = 3
        tags = ["satellite"]

    payload: dict[str, Any] = {
        "topic": topic,
        "title": f"[{event.severity.label_zh}] {event.title}",
        "message": f"{event.message}\n时间：{event.format_short_time()}",
        "priority": priority,
        "tags": tags,
    }
    headers: dict[str, str] = {}
    token = cfg.token.strip()
    if token:
        if ":" in token and not token.startswith("tk_"):
            b64 = base64.b64encode(token.encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {b64}"
        else:
            headers["Authorization"] = f"Bearer {token}"

    resp = client.post(base, json=payload, headers=headers)
    if 200 <= resp.status_code < 300:
        return NotifyResult("ntfy(安卓)", True, "推送成功")
    return NotifyResult("ntfy(安卓)", False, f"HTTP {resp.status_code}: {resp.text[:160]}")


def send_discord(cfg: DiscordConfig, event: AlertEvent, client: httpx.Client) -> NotifyResult:
    url = cfg.webhook_url.strip()
    if not url:
        return NotifyResult("Discord", False, "未填写 Webhook URL")

    embed: dict[str, Any] = {
        "title": f"[{event.severity.label_zh}] {event.title}",
        "description": event.message,
        "color": _severity_color_hex(event.severity),
        "footer": {"text": f"EVE-Sentinel · {event.format_short_time()}"},
    }
    payload: dict[str, Any] = {"embeds": [embed]}
    if cfg.mention.strip() and event.severity.rank >= AlertSeverity.HIGH.rank:
        payload["content"] = cfg.mention.strip()

    resp = client.post(url, json=payload)
    if 200 <= resp.status_code < 300:
        return NotifyResult("Discord", True, "推送成功")
    return NotifyResult("Discord", False, f"HTTP {resp.status_code}: {resp.text[:160]}")


def send_telegram(cfg: TelegramConfig, event: AlertEvent, client: httpx.Client) -> NotifyResult:
    if not cfg.bot_token.strip() or not cfg.chat_id.strip():
        return NotifyResult("Telegram", False, "未填写 Bot Token 或 Chat ID")

    api_base = cfg.api_base.strip().rstrip("/") or "https://api.telegram.org"
    url = f"{api_base}/bot{cfg.bot_token.strip()}/sendMessage"
    payload = {
        "chat_id": cfg.chat_id.strip(),
        "text": format_plain_text(event),
        "disable_web_page_preview": True,
    }
    resp = client.post(url, json=payload)
    if 200 <= resp.status_code < 300:
        data = resp.json()
        if data.get("ok"):
            return NotifyResult("Telegram", True, "推送成功")
        return NotifyResult("Telegram", False, str(data.get("description", data)))
    return NotifyResult("Telegram", False, f"HTTP {resp.status_code}: {resp.text[:160]}")


def send_pushplus(cfg: PushPlusConfig, event: AlertEvent, client: httpx.Client) -> NotifyResult:
    if not cfg.token.strip():
        return NotifyResult("PushPlus", False, "未填写 Token")

    payload: dict[str, Any] = {
        "token": cfg.token.strip(),
        "title": f"[EVE {event.severity.label_zh}] {event.title}",
        "content": f"时间：{event.format_short_time()}\n\n{event.message}",
        "template": "txt",
        "channel": cfg.channel.strip() or "wechat",
    }
    if cfg.topic.strip():
        payload["topic"] = cfg.topic.strip()

    resp = client.post("https://www.pushplus.plus/send", json=payload)
    if 200 <= resp.status_code < 300:
        data = resp.json()
        if data.get("code") == 200:
            return NotifyResult("PushPlus", True, "推送成功")
        return NotifyResult("PushPlus", False, str(data.get("msg", data)))
    return NotifyResult("PushPlus", False, f"HTTP {resp.status_code}: {resp.text[:160]}")


def send_feishu(cfg: FeishuConfig, event: AlertEvent, client: httpx.Client) -> NotifyResult:
    url = cfg.webhook_url.strip()
    if not url:
        return NotifyResult("飞书", False, "未填写 Webhook URL")

    payload: dict[str, Any] = {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {
                    "tag": "plain_text",
                    "content": f"[EVE {event.severity.label_zh}] {event.title}",
                },
                "template": _severity_feishu_template(event.severity),
            },
            "elements": [
                {
                    "tag": "markdown",
                    "content": f"{event.message}\n\n**时间**：{event.format_short_time()}",
                }
            ],
        },
    }

    secret = cfg.secret.strip()
    if secret:
        ts = str(int(time.time()))
        string_to_sign = f"{ts}\n{secret}".encode("utf-8")
        digest = hmac.new(string_to_sign, b"", digestmod=hashlib.sha256).digest()
        payload["timestamp"] = ts
        payload["sign"] = base64.b64encode(digest).decode("utf-8")

    resp = client.post(url, json=payload)
    if 200 <= resp.status_code < 300:
        data = resp.json()
        if data.get("code") == 0 or data.get("StatusCode") == 0:
            return NotifyResult("飞书", True, "推送成功")
        return NotifyResult("飞书", False, str(data.get("msg", data)))
    return NotifyResult("飞书", False, f"HTTP {resp.status_code}: {resp.text[:160]}")


def send_dingtalk(cfg: DingTalkConfig, event: AlertEvent, client: httpx.Client) -> NotifyResult:
    url = cfg.webhook_url.strip()
    if not url:
        return NotifyResult("钉钉", False, "未填写 Webhook URL")

    secret = cfg.secret.strip()
    if secret:
        ts = str(int(time.time() * 1000))
        string_to_sign = f"{ts}\n{secret}".encode("utf-8")
        digest = hmac.new(secret.encode("utf-8"), string_to_sign, digestmod=hashlib.sha256).digest()
        sign = quote_plus(base64.b64encode(digest).decode("utf-8"))
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}timestamp={ts}&sign={sign}"

    md_body = f"### [EVE {event.severity.label_zh}] {event.title}\n\n" + event.message.replace(
        "\n", "  \n"
    ) + f"  \n\n> 时间：{event.format_short_time()}"

    payload = {
        "msgtype": "markdown",
        "markdown": {
            "title": f"[EVE {event.severity.label_zh}] {event.title}",
            "text": md_body,
        },
    }
    resp = client.post(url, json=payload)
    if 200 <= resp.status_code < 300:
        data = resp.json()
        if data.get("errcode") == 0:
            return NotifyResult("钉钉", True, "推送成功")
        return NotifyResult("钉钉", False, str(data.get("errmsg", data)))
    return NotifyResult("钉钉", False, f"HTTP {resp.status_code}: {resp.text[:160]}")


def send_wecom(cfg: WeComConfig, event: AlertEvent, client: httpx.Client) -> NotifyResult:
    url = cfg.webhook_url.strip()
    if not url:
        return NotifyResult("企业微信", False, "未填写 Webhook URL")

    color_tag = "warning" if event.severity.rank >= AlertSeverity.HIGH.rank else "info"
    content = (
        f"<font color=\"{color_tag}\">**[EVE {event.severity.label_zh}] {event.title}**</font>\n"
        f"{event.message}\n"
        f"> 时间：{event.format_short_time()}"
    )
    payload = {
        "msgtype": "markdown",
        "markdown": {"content": content},
    }
    resp = client.post(url, json=payload)
    if 200 <= resp.status_code < 300:
        data = resp.json()
        if data.get("errcode") == 0:
            return NotifyResult("企业微信", True, "推送成功")
        return NotifyResult("企业微信", False, str(data.get("errmsg", data)))
    return NotifyResult("企业微信", False, f"HTTP {resp.status_code}: {resp.text[:160]}")


def send_qq_onebot(cfg: QQOneBotConfig, event: AlertEvent, client: httpx.Client) -> NotifyResult:
    base = cfg.api_base.strip().rstrip("/")
    target = cfg.target_id.strip()
    if not base or not target:
        return NotifyResult("QQ OneBot", False, "未填写 API 地址或目标 QQ/群号")

    try:
        target_num = int(target)
    except ValueError:
        return NotifyResult("QQ OneBot", False, "目标 QQ/群号必须是数字")

    headers: dict[str, str] = {}
    if cfg.access_token.strip():
        headers["Authorization"] = f"Bearer {cfg.access_token.strip()}"

    if cfg.target_type == "group":
        url = f"{base}/send_group_msg"
        payload = {"group_id": target_num, "message": format_plain_text(event)}
    else:
        url = f"{base}/send_private_msg"
        payload = {"user_id": target_num, "message": format_plain_text(event)}

    resp = client.post(url, json=payload, headers=headers)
    if 200 <= resp.status_code < 300:
        data = resp.json()
        if data.get("status") == "ok" or data.get("retcode") == 0:
            return NotifyResult("QQ OneBot", True, "推送成功")
        return NotifyResult("QQ OneBot", False, str(data.get("message") or data))
    return NotifyResult("QQ OneBot", False, f"HTTP {resp.status_code}: {resp.text[:160]}")


def _build_http_client(timeout: float = 10.0, use_proxy: bool = True) -> tuple[httpx.Client, bool]:
    """Create an httpx.Client immune to Windows `NO_PROXY` bare `::1` InvalidURL bugs.

    Returns `(client, using_proxy)`.
    """
    mounts: dict[str, httpx.BaseTransport] = {}
    using_proxy = False
    if use_proxy:
        try:
            proxies = urllib.request.getproxies()
        except Exception:
            proxies = {}
        for scheme in ("http", "https"):
            proxy_url = (proxies.get(scheme) or proxies.get("all") or "").strip()
            if not proxy_url:
                continue
            if "://" not in proxy_url:
                proxy_url = f"http://{proxy_url}"
            try:
                mounts[f"{scheme}://"] = httpx.HTTPTransport(proxy=proxy_url)
                using_proxy = True
            except Exception:
                # e.g. socks proxy without socksio or malformed proxy string -> fall back to direct
                continue
        if using_proxy:
            for local_host in ("localhost", "127.0.0.1"):
                mounts[f"all://{local_host}"] = httpx.HTTPTransport()

    client = httpx.Client(
        timeout=timeout,
        follow_redirects=True,
        trust_env=False,
        mounts=mounts or None,
    )
    return client, using_proxy


def _invoke_provider(
    provider_key: str,
    notifiers_cfg: NotifiersConfig,
    event: AlertEvent,
    client: httpx.Client,
) -> NotifyResult:
    if provider_key == "bark":
        return send_bark(notifiers_cfg.bark, event, client)
    if provider_key == "ntfy":
        return send_ntfy(notifiers_cfg.ntfy, event, client)
    if provider_key == "discord":
        return send_discord(notifiers_cfg.discord, event, client)
    if provider_key == "telegram":
        return send_telegram(notifiers_cfg.telegram, event, client)
    if provider_key == "pushplus":
        return send_pushplus(notifiers_cfg.pushplus, event, client)
    if provider_key == "feishu":
        return send_feishu(notifiers_cfg.feishu, event, client)
    if provider_key == "dingtalk":
        return send_dingtalk(notifiers_cfg.dingtalk, event, client)
    if provider_key == "wecom":
        return send_wecom(notifiers_cfg.wecom, event, client)
    if provider_key == "qq_onebot":
        return send_qq_onebot(notifiers_cfg.qq_onebot, event, client)
    return NotifyResult(provider_key, False, f"未知推送通道: {provider_key}")


def dispatch_single_provider(
    provider_key: str,
    notifiers_cfg: NotifiersConfig,
    event: AlertEvent,
    timeout: float = 10.0,
) -> NotifyResult:
    """Send an alert to one named provider synchronously (for test buttons & worker threads)."""
    try:
        client, using_proxy = _build_http_client(timeout=timeout, use_proxy=True)
        try:
            with client:
                return _invoke_provider(provider_key, notifiers_cfg, event, client)
        except (httpx.ProxyError, httpx.ConnectError) as proxy_exc:
            if not using_proxy:
                raise proxy_exc
            # Proxy may be closed/stale; automatically retry once via direct connection
            direct_client, _ = _build_http_client(timeout=timeout, use_proxy=False)
            with direct_client:
                return _invoke_provider(provider_key, notifiers_cfg, event, direct_client)
    except Exception as exc:
        return NotifyResult(provider_key, False, f"网络/请求异常: {exc}")
