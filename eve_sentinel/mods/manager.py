"""Mod discovery, isolated hot-loader, zip importer, timer scheduler, and event dispatcher."""

from __future__ import annotations

import ast
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
import importlib.util
import json
from pathlib import Path
import re
import shutil
import sys
import threading
import time
import traceback
from typing import Any, Callable, Optional
import uuid
import zipfile

from ..config import get_app_patch_dir, get_bundle_dir, get_mod_configs_dir, get_mods_dir
from ..core.chatlog import ChatMessage
from ..core.gamelog import GamelogEntry
from ..models import AlertEvent, CharacterLocation, LocalVisionSnapshot, LocalWatchZone
from .sdk import MOD_API_VERSION, ModContext, ModManifest, ModVisionToolkit, SentinelMod, SettingField

VALID_HOOKS = ("chat", "gamelog", "vision", "location", "alert", "start", "stop")
SAFE_MOD_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{2,48}$")


@dataclass
class _ModTimer:
    timer_id: str
    mod_id: str
    interval_sec: float
    callback: Callable[[], None]
    only_when_running: bool
    next_run: float


@dataclass
class ModRecord:
    manifest: ModManifest
    enabled: bool = False
    loaded: bool = False
    instance: Optional[SentinelMod] = None
    module: Any = None
    context: Optional[ModContext] = None
    settings_schema: list[SettingField] = field(default_factory=list)
    last_error: str = ""
    logs: deque[str] = field(default_factory=lambda: deque(maxlen=150))


def _extract_single_file_meta(py_path: Path) -> ModManifest:
    """Safely inspect a single-file `.py` Mod's `MOD_META` dict via AST without executing it."""
    mod_id = py_path.stem
    meta: dict[str, Any] = {}
    try:
        tree = ast.parse(py_path.read_text(encoding="utf-8", errors="ignore"))
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name) and tgt.id == "MOD_META":
                        val = ast.literal_eval(node.value)
                        if isinstance(val, dict):
                            meta = val
                        break
    except Exception:
        pass
    return ModManifest(
        id=str(meta.get("id") or mod_id).strip() or mod_id,
        name=str(meta.get("name") or mod_id).strip() or mod_id,
        version=str(meta.get("version") or "1.0.0").strip(),
        author=str(meta.get("author") or "Community").strip(),
        description=str(meta.get("description") or "单文件 Python Mod").strip(),
        entry=py_path.name,
        api_version=str(meta.get("api_version") or MOD_API_VERSION),
        tags=[str(t) for t in (meta.get("tags") or [])],
        source_path=py_path,
        is_single_file=True,
    )


class ModManager:
    """Thread-safe plugin manager with full exception isolation and zero idle CPU overhead."""

    def __init__(
        self,
        controller: Any,
        mods_dir: Optional[Path] = None,
        configs_dir: Optional[Path] = None,
        on_mods_changed: Optional[Callable[[], None]] = None,
        on_hud_changed: Optional[Callable[[], None]] = None,
        on_log_appended: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self.controller = controller
        self.mods_dir = Path(mods_dir) if mods_dir is not None else get_mods_dir()
        self.configs_dir = Path(configs_dir) if configs_dir is not None else get_mod_configs_dir()
        self.vision = ModVisionToolkit()
        self._on_mods_changed = on_mods_changed
        self._on_hud_changed = on_hud_changed
        self._on_log_appended = on_log_appended

        self._lock = threading.RLock()
        self._records: dict[str, ModRecord] = {}
        self._hooks: dict[str, list[tuple[str, Callable[..., Any]]]] = {k: [] for k in VALID_HOOKS}
        self._timers: dict[str, _ModTimer] = {}
        self._hud_lines: dict[tuple[str, str], tuple[str, str]] = {}

        self._timer_stop = threading.Event()
        self._timer_wake = threading.Event()
        self._timer_thread: Optional[threading.Thread] = None

        self._ensure_dirs_and_seed_examples()

    def _ensure_dirs_and_seed_examples(self) -> None:
        self.mods_dir.mkdir(parents=True, exist_ok=True)
        self.configs_dir.mkdir(parents=True, exist_ok=True)
        # Prefer patched example mods if an incremental patch is active, else bundled mods
        patch_mods = get_app_patch_dir() / "mods"
        bundle_mods = get_bundle_dir() / "mods"
        for src_mods in (patch_mods, bundle_mods):
            if not src_mods.exists() or src_mods.resolve() == self.mods_dir.resolve():
                continue
            try:
                for item in src_mods.iterdir():
                    if item.name.startswith(".") or item.name == "__pycache__":
                        continue
                    dest = self.mods_dir / item.name
                    if dest.exists():
                        continue
                    if item.is_dir():
                        shutil.copytree(item, dest)
                    elif item.is_file() and item.suffix.lower() == ".py":
                        shutil.copy2(item, dest)
            except OSError:
                pass

    def discover_mods(self) -> list[ModRecord]:
        """Scan `mods/` for folder Mods (`mod.json`) and single-file `.py` Mods."""
        self.mods_dir.mkdir(parents=True, exist_ok=True)
        found: dict[str, ModManifest] = {}
        for item in sorted(self.mods_dir.iterdir(), key=lambda p: p.name.lower()):
            if item.name.startswith((".", "_")) or item.name == "__pycache__":
                continue
            if item.is_dir():
                mf_path = item / "mod.json"
                if not mf_path.exists():
                    continue
                try:
                    raw = json.loads(mf_path.read_text(encoding="utf-8-sig"))
                    mid = str(raw.get("id") or item.name).strip() or item.name
                    found[mid] = ModManifest(
                        id=mid,
                        name=str(raw.get("name") or mid).strip(),
                        version=str(raw.get("version") or "1.0.0").strip(),
                        author=str(raw.get("author") or "Community").strip(),
                        description=str(raw.get("description") or "").strip(),
                        entry=str(raw.get("entry") or "main.py").strip(),
                        api_version=str(raw.get("api_version") or MOD_API_VERSION),
                        tags=[str(t) for t in (raw.get("tags") or [])],
                        source_path=item,
                        is_single_file=False,
                    )
                except Exception:
                    continue
            elif item.is_file() and item.suffix.lower() == ".py":
                mf = _extract_single_file_meta(item)
                found[mf.id] = mf

        with self._lock:
            # Unload mods whose files were deleted from disk
            for gone_id in [mid for mid in self._records if mid not in found]:
                self._unload_locked(gone_id)
                self._records.pop(gone_id, None)
            # Register newly discovered or refresh metadata of existing
            for mid, mf in found.items():
                if mid in self._records:
                    self._records[mid].manifest = mf
                else:
                    self._records[mid] = ModRecord(manifest=mf)
            return list(self._records.values())


    def list_mods(self) -> list[ModRecord]:
        with self._lock:
            return list(self._records.values())

    def get_mod(self, mod_id: str) -> Optional[ModRecord]:
        with self._lock:
            return self._records.get(mod_id)

    def enabled_mod_ids(self) -> list[str]:
        with self._lock:
            return [mid for mid, rec in self._records.items() if rec.enabled]

    def load_enabled_mods(self, enabled_ids: list[str]) -> None:
        self.discover_mods()
        target = set(enabled_ids)
        with self._lock:
            for mid in list(self._records.keys()):
                if mid in target:
                    self._load_locked(mid)
                elif self._records[mid].loaded:
                    self._unload_locked(mid)
        if self._on_mods_changed:
            self._on_mods_changed()

    def enable_mod(self, mod_id: str) -> tuple[bool, str]:
        with self._lock:
            ok, msg = self._load_locked(mod_id)
        if self._on_mods_changed:
            self._on_mods_changed()
        return ok, msg

    def disable_mod(self, mod_id: str) -> None:
        with self._lock:
            self._unload_locked(mod_id)
        if self._on_mods_changed:
            self._on_mods_changed()

    def reload_mod(self, mod_id: str) -> tuple[bool, str]:
        self.discover_mods()
        with self._lock:
            rec = self._records.get(mod_id)
            if rec is None:
                return False, f"未找到 Mod：{mod_id}"
            was_enabled = rec.enabled or rec.loaded
            self._unload_locked(mod_id)
            if was_enabled:
                ok, msg = self._load_locked(mod_id)
            else:
                ok, msg = True, "已刷新元数据（当前未启用）"
        if self._on_mods_changed:
            self._on_mods_changed()
        return ok, msg

    def _load_locked(self, mod_id: str) -> tuple[bool, str]:
        rec = self._records.get(mod_id)
        if rec is None:
            return False, f"未找到 Mod：{mod_id}"
        if rec.loaded:
            rec.enabled = True
            return True, "已运行"

        mf = rec.manifest
        entry_path = mf.source_path if mf.is_single_file else (mf.source_path / mf.entry)
        if entry_path is None or not entry_path.exists():
            rec.last_error = f"入口文件不存在：{entry_path}"
            rec.enabled = False
            return False, rec.last_error

        mod_dir = entry_path.parent
        mod_module_name = f"eve_sentinel_mod_{re.sub(r'[^0-9A-Za-z_]', '_', mod_id)}"
        added_sys_path = False
        try:
            if not mf.is_single_file and str(mod_dir) not in sys.path:
                sys.path.insert(0, str(mod_dir))
                added_sys_path = True
            spec = importlib.util.spec_from_file_location(mod_module_name, str(entry_path))
            if spec is None or spec.loader is None:
                raise RuntimeError(f"无法创建模块加载器：{entry_path}")
            module = importlib.util.module_from_spec(spec)
            sys.modules[mod_module_name] = module
            spec.loader.exec_module(module)

            ctx = ModContext(mod_id=mod_id, manager=self, mod_dir=mod_dir)
            instance: Optional[SentinelMod] = None

            # Locate SentinelMod subclass or `create_mod()` or `setup(ctx)`
            if hasattr(module, "create_mod") and callable(module.create_mod):
                cand = module.create_mod()
                if isinstance(cand, SentinelMod):
                    instance = cand
            if instance is None:
                for obj in vars(module).values():
                    if (
                        isinstance(obj, type)
                        and issubclass(obj, SentinelMod)
                        and obj is not SentinelMod
                    ):
                        instance = obj()
                        break

            schema = list(getattr(instance, "SETTINGS_SCHEMA", None) or getattr(module, "SETTINGS_SCHEMA", None) or [])
            rec.module = module
            rec.instance = instance
            rec.context = ctx
            rec.settings_schema = [f for f in schema if isinstance(f, SettingField)]
            rec.last_error = ""
            rec.enabled = True
            rec.loaded = True

            if instance is not None:
                self._bind_oop_hooks_locked(mod_id, instance, ctx)
                instance.on_load(ctx)
            elif hasattr(module, "setup") and callable(module.setup):
                module.setup(ctx)
            else:
                raise RuntimeError("Mod 缺少 `SentinelMod` 子类或 `setup(ctx)` 入口函数")

            if self.controller.is_running:
                self._call_mod_safe(mod_id, lambda: instance.on_start(ctx) if instance else None)
            self.append_mod_log(mod_id, f"Mod 加载成功 (v{mf.version})")
            return True, "加载成功"
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=4)}"
            self._unload_locked(mod_id)
            rec.last_error = err
            rec.enabled = False
            self.append_mod_log(mod_id, f"加载失败: {exc}")
            return False, f"加载失败: {exc}"
        finally:
            if added_sys_path and str(mod_dir) in sys.path:
                try:
                    sys.path.remove(str(mod_dir))
                except ValueError:
                    pass


    def _bind_oop_hooks_locked(self, mod_id: str, inst: SentinelMod, ctx: ModContext) -> None:
        """Auto-register only overridden SentinelMod hook methods so idle hooks have zero cost."""
        pairs = (
            ("chat", "on_chat_message"),
            ("gamelog", "on_gamelog"),
            ("vision", "on_vision_snapshot"),
            ("location", "on_location_changed"),
            ("alert", "on_alert"),
            ("start", "on_start"),
            ("stop", "on_stop"),
        )
        cls = type(inst)
        for hook_name, method_name in pairs:
            if getattr(cls, method_name, None) is not getattr(SentinelMod, method_name, None):
                fn = getattr(inst, method_name)
                if hook_name in ("start", "stop"):
                    self._hooks[hook_name].append((mod_id, lambda _fn=fn, _c=ctx: _fn(_c)))
                else:
                    self._hooks[hook_name].append((mod_id, lambda *a, _fn=fn, _c=ctx: _fn(_c, *a)))

    def _unload_locked(self, mod_id: str) -> None:
        rec = self._records.get(mod_id)
        if rec is None:
            return
        if rec.loaded:
            if rec.instance is not None and rec.context is not None:
                self._call_mod_safe(mod_id, lambda: rec.instance.on_unload(rec.context))
            elif rec.module is not None and hasattr(rec.module, "teardown") and rec.context is not None:
                self._call_mod_safe(mod_id, lambda: rec.module.teardown(rec.context))
        for hook_list in self._hooks.values():
            hook_list[:] = [(mid, fn) for mid, fn in hook_list if mid != mod_id]
        for tid in [tid for tid, t in self._timers.items() if t.mod_id == mod_id]:
            self._timers.pop(tid, None)
        self._timer_wake.set()
        removed_hud = False
        for k in [k for k in self._hud_lines if k[0] == mod_id]:
            self._hud_lines.pop(k, None)
            removed_hud = True
        rec.loaded = False
        rec.enabled = False
        rec.instance = None
        rec.module = None
        rec.context = None
        if removed_hud and self._on_hud_changed:
            self._on_hud_changed()

    def register_hook(self, mod_id: str, event_name: str, callback: Callable[..., Any]) -> None:
        key = str(event_name or "").strip().lower()
        if key not in VALID_HOOKS:
            raise ValueError(f"不支持的事件类型 '{event_name}'，可选：{', '.join(VALID_HOOKS)}")
        with self._lock:
            self._hooks[key].append((mod_id, callback))

    def has_gamelog_subscribers(self) -> bool:
        with self._lock:
            return len(self._hooks["gamelog"]) > 0

    def has_chat_subscribers(self) -> bool:
        with self._lock:
            return len(self._hooks["chat"]) > 0

    def register_timer(
        self,
        mod_id: str,
        interval_ms: int,
        callback: Callable[[], None],
        only_when_running: bool = True,
    ) -> str:
        tid = f"{mod_id}:{uuid.uuid4().hex[:8]}"
        sec = max(0.1, float(interval_ms) / 1000.0)
        with self._lock:
            self._timers[tid] = _ModTimer(
                timer_id=tid,
                mod_id=mod_id,
                interval_sec=sec,
                callback=callback,
                only_when_running=only_when_running,
                next_run=time.monotonic() + sec,
            )
            self._ensure_timer_thread_locked()
            self._timer_wake.set()
        return tid

    def unregister_timer(self, mod_id: str, timer_id: str) -> None:
        with self._lock:
            t = self._timers.get(timer_id)
            if t is not None and t.mod_id == mod_id:
                self._timers.pop(timer_id, None)
                self._timer_wake.set()

    def _ensure_timer_thread_locked(self) -> None:
        if self._timer_thread is not None and self._timer_thread.is_alive():
            return
        self._timer_stop.clear()
        self._timer_thread = threading.Thread(
            target=self._timer_loop, name="EVE-ModTimers", daemon=True
        )
        self._timer_thread.start()

    def _timer_loop(self) -> None:
        while not self._timer_stop.is_set():
            due: list[_ModTimer] = []
            wait_sec = 1.0
            now = time.monotonic()
            with self._lock:
                if not self._timers:
                    wait_sec = 2.0
                else:
                    earliest = now + 2.0
                    for t in self._timers.values():
                        if now >= t.next_run:
                            t.next_run = now + t.interval_sec
                            if not t.only_when_running or self.controller.is_running:
                                due.append(t)
                        if t.next_run < earliest:
                            earliest = t.next_run
                    wait_sec = max(0.05, min(1.0, earliest - now))
            for t in due:
                self._call_mod_safe(t.mod_id, t.callback)
            self._timer_wake.wait(wait_sec)
            self._timer_wake.clear()


    def _call_mod_safe(self, mod_id: str, fn: Callable[[], Any]) -> Any:
        try:
            return fn()
        except Exception as exc:
            with self._lock:
                rec = self._records.get(mod_id)
                if rec is not None:
                    rec.last_error = f"{type(exc).__name__}: {exc}"
            self.append_mod_log(mod_id, f"[异常已隔离] {type(exc).__name__}: {exc}")
            return None

    def dispatch_chat(self, msg: ChatMessage) -> None:
        with self._lock:
            hooks = list(self._hooks["chat"])
        for mod_id, fn in hooks:
            self._call_mod_safe(mod_id, lambda _fn=fn: _fn(msg))

    def dispatch_gamelog(self, entry: GamelogEntry) -> None:
        with self._lock:
            hooks = list(self._hooks["gamelog"])
        for mod_id, fn in hooks:
            self._call_mod_safe(mod_id, lambda _fn=fn: _fn(entry))

    def dispatch_vision(self, zone: LocalWatchZone, snapshot: LocalVisionSnapshot) -> None:
        with self._lock:
            hooks = list(self._hooks["vision"])
        for mod_id, fn in hooks:
            self._call_mod_safe(mod_id, lambda _fn=fn: _fn(zone, snapshot))

    def dispatch_location(self, locations: list[CharacterLocation]) -> None:
        with self._lock:
            hooks = list(self._hooks["location"])
        for mod_id, fn in hooks:
            self._call_mod_safe(mod_id, lambda _fn=fn: _fn(locations))

    def dispatch_alert(self, event: AlertEvent) -> bool:
        """Let Mods inspect/modify or suppress (`return False`) an alert. Returns True to allow."""
        with self._lock:
            hooks = list(self._hooks["alert"])
        for mod_id, fn in hooks:
            res = self._call_mod_safe(mod_id, lambda _fn=fn: _fn(event))
            if res is False:
                return False
        return True

    def dispatch_start(self) -> None:
        with self._lock:
            hooks = list(self._hooks["start"])
        for mod_id, fn in hooks:
            self._call_mod_safe(mod_id, fn)

    def dispatch_stop(self) -> None:
        with self._lock:
            hooks = list(self._hooks["stop"])
        for mod_id, fn in hooks:
            self._call_mod_safe(mod_id, fn)

    def get_mod_settings(self, mod_id: str) -> dict[str, Any]:
        defaults: dict[str, Any] = {}
        with self._lock:
            rec = self._records.get(mod_id)
            if rec is not None:
                for fld in rec.settings_schema:
                    defaults[fld.key] = fld.default
        cfg_file = self.configs_dir / f"{mod_id}.json"
        if cfg_file.exists():
            try:
                loaded = json.loads(cfg_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    defaults.update(loaded)
            except Exception:
                pass
        return defaults

    def save_mod_settings(self, mod_id: str, data: dict[str, Any]) -> None:
        self.configs_dir.mkdir(parents=True, exist_ok=True)
        cfg_file = self.configs_dir / f"{mod_id}.json"
        cfg_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        with self._lock:
            rec = self._records.get(mod_id)
            inst = rec.instance if (rec and rec.loaded) else None
            ctx = rec.context if (rec and rec.loaded) else None
        if inst is not None and ctx is not None:
            self._call_mod_safe(mod_id, lambda: inst.on_settings_changed(ctx, dict(data)))

    def append_mod_log(self, mod_id: str, message: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {message}"
        with self._lock:
            rec = self._records.get(mod_id)
            if rec is not None:
                rec.logs.append(line)
        if self._on_log_appended:
            self._on_log_appended(mod_id, line)

    def set_mod_hud_line(self, mod_id: str, key: str, text: str, color: str = "#38bdf8") -> None:
        with self._lock:
            self._hud_lines[(mod_id, str(key))] = (str(text), str(color))
        if self._on_hud_changed:
            self._on_hud_changed()

    def clear_mod_hud_line(self, mod_id: str, key: Optional[str] = None) -> None:
        changed = False
        with self._lock:
            if key is None:
                for k in [k for k in self._hud_lines if k[0] == mod_id]:
                    self._hud_lines.pop(k, None)
                    changed = True
            elif (mod_id, str(key)) in self._hud_lines:
                self._hud_lines.pop((mod_id, str(key)), None)
                changed = True
        if changed and self._on_hud_changed:
            self._on_hud_changed()

    def get_hud_lines(self) -> list[tuple[str, str]]:
        with self._lock:
            return list(self._hud_lines.values())

    def import_zip(self, zip_path: Path) -> tuple[bool, str]:
        """Safely extract a `.zip` Mod archive into `mods/` (blocks path traversal)."""
        zp = Path(zip_path)
        if not zp.exists() or not zipfile.is_zipfile(zp):
            return False, "选择的不是有效的 .zip 压缩包"
        self.mods_dir.mkdir(parents=True, exist_ok=True)
        try:
            with zipfile.ZipFile(zp, "r") as zf:
                names = [n for n in zf.namelist() if not n.startswith("__MACOSX/")]
                if not names:
                    return False, "压缩包为空"
                # Check if files sit directly at root (need wrapping folder) or already under 1 top folder
                top_parts = {Path(n).parts[0] for n in names if Path(n).parts}
                has_root_manifest = "mod.json" in names
                is_single_py = len(names) == 1 and names[0].lower().endswith(".py")
                base_target = self.mods_dir
                if has_root_manifest or (not is_single_py and len(top_parts) > 1):
                    stem = re.sub(r"[^0-9A-Za-z_\-]", "_", zp.stem) or "imported_mod"
                    base_target = self.mods_dir / stem
                    base_target.mkdir(parents=True, exist_ok=True)
                resolved_base = base_target.resolve()
                for info in zf.infolist():
                    if info.filename.startswith("__MACOSX/"):
                        continue
                    dest = (base_target / info.filename).resolve()
                    if not str(dest).startswith(str(resolved_base)):
                        return False, f"检测到不安全的压缩包路径：{info.filename}"
                    if info.is_dir():
                        dest.mkdir(parents=True, exist_ok=True)
                    else:
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        with zf.open(info, "r") as src, dest.open("wb") as dst:
                            shutil.copyfileobj(src, dst)
            self.discover_mods()
            return True, f"已导入 Mod 包：{zp.name}"
        except Exception as exc:
            return False, f"导入失败：{exc}"

    def create_mod_template(self, mod_id: str, name: str, author: str = "Pilot") -> tuple[bool, Path | str]:
        """Generate a starter folder Mod (`mod.json` + `main.py`) in `mods/`."""
        clean_id = re.sub(r"[^0-9A-Za-z_\-]", "_", (mod_id or "").strip())
        if not SAFE_MOD_ID_RE.match(clean_id):
            return False, "Mod ID 需为 2~48 位英文字母、数字、下划线或短横线"
        target_dir = self.mods_dir / clean_id
        if target_dir.exists():
            return False, f"目录已存在：{target_dir}"
        target_dir.mkdir(parents=True, exist_ok=True)
        manifest = {
            "id": clean_id,
            "name": (name or clean_id).strip(),
            "version": "1.0.0",
            "author": (author or "Pilot").strip(),
            "description": "自定义 EVE-Sentinel Mod（支持日志、视觉 OCR、星图 HUD 与自定义 UI）",
            "entry": "main.py",
            "api_version": MOD_API_VERSION,
            "tags": ["自定义"],
        }
        (target_dir / "mod.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        starter_py = '''"""Starter EVE-Sentinel Mod generated by Mod Center."""

from eve_sentinel.mods import AlertSeverity, ModContext, SentinelMod, SettingField


class CustomMod(SentinelMod):
    SETTINGS_SCHEMA = [
        SettingField("enabled_hud", "在星图左上角显示状态行", "bool", True),
        SettingField("keyword", "触发提醒关键词", "str", "官员"),
        SettingField("scan_interval_ms", "定时检测间隔", "int", 2000, min_val=500, max_val=30000, suffix=" ms"),
    ]

    def on_load(self, ctx: ModContext) -> None:
        cfg = ctx.get_settings()
        if cfg.get("enabled_hud"):
            ctx.set_hud_line("status", f"🧩 {ctx.mod_id} 运行中", "#a78bfa")
        ctx.log("自定义 Mod 已加载，可以开始监听聊天 / 战斗日志 / 视觉画面！")

    def on_chat_message(self, ctx: ModContext, msg) -> None:
        kw = str(ctx.get_settings().get("keyword") or "").strip()
        if kw and kw.lower() in msg.text.lower():
            ctx.emit_alert(
                title=f"[{ctx.mod_id}] 命中关键词：{kw}",
                message=f"[{msg.channel}] {msg.speaker}: {msg.text}",
                severity=AlertSeverity.HIGH,
                tts_text=f"自定义检测触发，命中关键词 {kw}",
                cooldown_key=f"kw:{kw}",
                cooldown_sec=10,
            )

    def on_gamelog(self, ctx: ModContext, entry) -> None:
        # 监听 EVE 战斗 / 通知 / 赏金 / 挖矿日志
        pass
'''
        (target_dir / "main.py").write_text(starter_py, encoding="utf-8")
        self.discover_mods()
        return True, target_dir

    def shutdown(self) -> None:
        self._timer_stop.set()
        self._timer_wake.set()
        if self._timer_thread is not None and self._timer_thread.is_alive():
            self._timer_thread.join(timeout=2.0)
        with self._lock:
            for mid in list(self._records.keys()):
                if self._records[mid].loaded:
                    self._unload_locked(mid)
