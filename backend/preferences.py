"""Profile edits for the local panel. Never serialize stored provider credentials."""

from __future__ import annotations

import io
import json
import os
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import NamedTemporaryFile

from dotenv.parser import parse_stream

from backend.ai_coach.llm_client import LLMConfig, normalize_base_url
from backend.models.schemas import CoachInput, Settings, UpdateOptions, VisionOptions
from backend.vision_matcher.roi_locator import ROIProfile

_KEYS = ("OPENAI_BASE_URL", "OPENAI_MODEL", "OPENAI_API_KEY")


class SettingsError(ValueError):
    """Only fixed, user-facing messages are allowed across the local HTTP boundary."""


def _replace(file: Path, data: bytes):
    file.parent.mkdir(parents=True, exist_ok=True)
    if file.is_symlink():
        raise SettingsError("请将配置保存为本机普通文件。")
    with NamedTemporaryFile(dir=file.parent, prefix=".pilot-", delete=False) as temp:
        name = Path(temp.name)
        try:
            temp.write(data)
            temp.flush()
            os.fsync(temp.fileno())
        except OSError:
            temp.close()
            name.unlink(missing_ok=True)
            raise
    try:
        os.replace(name, file)
    finally:
        name.unlink(missing_ok=True)


def _quote(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


class Preferences:
    def __init__(self, profile: Path):
        self.env = profile / ".env"
        self.settings = profile / "config" / "settings.json"
        self.roi = self.settings.with_name("roi_profile.json")
        # Older builds reject unknown settings.json fields. Keep rollbacks usable.
        self.updates = self.settings.with_name("updates.local.json")

    def read_updates(self) -> bool:
        try:
            with self.updates.open("rb") as file:
                data = file.read(1025)
            return len(data) <= 1024 and UpdateOptions.model_validate_json(data).enabled
        except FileNotFoundError:
            return True
        except (OSError, ValueError):
            # Never assume permission after a damaged opt-out.
            return False

    def save_updates(self, options: UpdateOptions):
        _replace(self.updates, (options.model_dump_json() + "\n").encode())

    def _read(self):
        original = self.env.read_bytes() if self.env.is_file() else None
        bindings = list(parse_stream(io.StringIO((original or b"").decode("utf-8-sig"))))
        fields = {b.key: (b.value or "").strip() for b in bindings if b.key in _KEYS}
        address, model, key = (fields.get(k, "") for k in _KEYS)
        try:
            address = normalize_base_url(address) if address else ""
        except ValueError:
            address = ""  # A malformed hand-edited URL may contain credentials.
        return original, bindings, address, model, key

    def public(self, enabled: bool) -> dict:
        _, _, address, model, key = self._read()
        return {
            "enabled": enabled,
            "base_url": address,
            "model": model,
            "has_key": bool(key),
            "connect_timeout": 3,
            "read_timeout": 8,
        }

    def _resolve(self, draft: CoachInput, *, testing: bool):
        original, bindings, old_url, _, saved_key = self._read()
        try:
            url = normalize_base_url(draft.base_url) if draft.base_url.strip() else ""
        except ValueError as exc:
            raise SettingsError(str(exc)) from None
        model = draft.model.strip()
        key = draft.api_key.get_secret_value().strip()
        if draft.clear_key:
            if testing or draft.enabled or key:
                raise SettingsError("清除密钥前请关闭参谋，不要同时填写新密钥。")
        elif not key and saved_key:
            if not old_url or old_url != url:
                raise SettingsError("服务地址已变更，请重新输入密钥，或关闭参谋并清除原密钥。")
            key = saved_key
        if key and not url:
            raise SettingsError("保存密钥时请同时填写服务地址。")
        if any(ord(c) < 32 for c in model) or any(not 33 <= ord(c) <= 126 for c in key):
            raise SettingsError("模型名或密钥格式有误，请检查空格和换行。")
        if (testing or draft.enabled) and not (url and model and key):
            raise SettingsError("请填写服务地址、模型名称和 API 密钥。")
        config = None
        if url and model and key:
            try:
                config = LLMConfig(url, model, key)
            except ValueError:
                raise SettingsError("请检查服务地址、模型名称和密钥格式。") from None
        return config, original, bindings, (url, model, key)

    def for_test(self, draft: CoachInput) -> LLMConfig:
        return self._resolve(draft, testing=True)[0]

    def update_settings(self, **updates: bool):
        data = json.loads(self.settings.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise SettingsError("本地设置格式有误，请检查 settings.json。")
        data.update(updates)
        Settings.model_validate(data)
        _replace(self.settings, (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode())

    def read_vision(self):
        try:
            return ROIProfile.load(self.roi) if self.roi.is_file() else ROIProfile.standard()
        except (TypeError, ValueError):
            # The capture thread itself fails closed on a broken profile.
            # The settings screen must still allow disabling or re-calibrating it.
            return ROIProfile.standard()

    def save_vision(self, options: VisionOptions):
        original = self.roi.read_bytes() if self.roi.is_file() else None
        if options.auto_record and not options.enabled:
            raise SettingsError("请先开启图标识别，再启用自动记录。")
        profile = (
            ROIProfile.standard()
            if options.reset_hud and options.reset_cards
            else self.read_vision()
        )
        if options.reset_cards:
            profile = profile.reset_cards()
        if options.reset_hud:
            profile = replace(profile, hud_centers=None, hud_size=None)
        profile = replace(profile, monitor=options.monitor)
        for hud, mark in ((False, options.cards), (True, options.hud)):
            if mark is not None:
                try:
                    profile = profile.with_calibration(
                        mark.width, mark.height, mark.points, hud=hud
                    )
                except ValueError as exc:
                    raise SettingsError(str(exc)) from None
        _replace(self.roi, (json.dumps(asdict(profile), indent=2) + "\n").encode())
        try:
            self.update_settings(
                enable_icon_matcher=options.enabled,
                show_card_scores=options.show_card_scores,
                windows_ocr_fallback=options.windows_ocr,
                enable_auto_record=options.auto_record,
                enable_death_recap=options.death_recap,
            )
        except (ValueError, TypeError, OSError):
            if original is None:
                self.roi.unlink(missing_ok=True)
            else:
                _replace(self.roi, original)
            raise
        return profile

    def save_coach(self, draft: CoachInput) -> LLMConfig | None:
        config, original, bindings, values = self._resolve(draft, testing=False)
        if any(line.error for line in bindings):
            raise SettingsError("本地 .env 存在格式错误，已保留原文件。")
        other = "".join(line.original.string for line in bindings if line.key not in _KEYS)
        if other and not other.endswith("\n"):
            other += "\n"
        content = other + "".join(
            f"{name}={_quote(value)}\n" for name, value in zip(_KEYS, values, strict=True)
        )
        _replace(self.env, content.encode("utf-8"))
        try:
            self.update_settings(enable_ai=draft.enabled)
        except (ValueError, OSError, TypeError):
            # Do not switch the saved service if updating the enable flag fails.
            if original is None:
                self.env.unlink(missing_ok=True)
            else:
                _replace(self.env, original)
            raise
        return config if draft.enabled else None
