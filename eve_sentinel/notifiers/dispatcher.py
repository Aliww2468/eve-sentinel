"""Asynchronous notification fan-out dispatcher."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import threading
from typing import Callable, Optional

from ..config import NotifiersConfig
from ..models import AlertEvent
from .providers import NotifyResult, dispatch_single_provider, severity_meets_threshold


class NotificationDispatcher:
    """Fans out AlertEvents asynchronously to all enabled mobile/IM channels."""

    PROVIDER_KEYS = (
        "bark",
        "ntfy",
        "discord",
        "telegram",
        "pushplus",
        "feishu",
        "dingtalk",
        "wecom",
        "qq_onebot",
    )

    def __init__(
        self,
        config: NotifiersConfig,
        on_result: Optional[Callable[[NotifyResult], None]] = None,
    ) -> None:
        self._config = config
        self._on_result = on_result
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="EVE-Notify")

    def update_config(self, config: NotifiersConfig) -> None:
        with self._lock:
            self._config = config

    def dispatch(self, event: AlertEvent) -> None:
        with self._lock:
            cfg = self._config

        for key in self.PROVIDER_KEYS:
            sub_cfg = getattr(cfg, key, None)
            if sub_cfg is None or not getattr(sub_cfg, "enabled", False):
                continue
            min_sev = getattr(sub_cfg, "min_severity", "high")
            if not severity_meets_threshold(event.severity, min_sev):
                continue
            self._executor.submit(self._send_task, key, cfg, event)

    def send_test(
        self,
        provider_key: str,
        cfg_override: Optional[NotifiersConfig] = None,
        callback: Optional[Callable[[NotifyResult], None]] = None,
    ) -> None:
        from ..models import AlertSeverity, AlertSource

        test_event = AlertEvent(
            severity=AlertSeverity.HIGH,
            source=AlertSource.SYSTEM,
            title="推送通道连通性测试",
            message=(
                "如果你在手机或群聊里收到了这条消息，说明 EVE-Sentinel 推送配置已经正常生效啦！\n"
                "模拟预警：距离 2 跳 · 1DQ1-A [3+人]"
            ),
        )
        with self._lock:
            cfg = cfg_override or self._config

        def _job() -> None:
            res = dispatch_single_provider(provider_key, cfg, test_event)
            if callback:
                try:
                    callback(res)
                except Exception:
                    pass
            elif self._on_result:
                try:
                    self._on_result(res)
                except Exception:
                    pass

        self._executor.submit(_job)

    def _send_task(self, key: str, cfg: NotifiersConfig, event: AlertEvent) -> None:
        res = dispatch_single_provider(key, cfg, event)
        if self._on_result:
            try:
                self._on_result(res)
            except Exception:
                pass

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)
