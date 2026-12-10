from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast

ActionHigh = Literal["kick", "ban", "softban", "report_only"]
ActionMedium = Literal["delete_and_report", "delete_only"]
OpenAIImageDetail = Literal["low", "high"]

UNSET = object()

DEFAULT_OPENAI_MODEL = "gpt-6-luna"
# Phone screenshots are tall. Shrunk to 512px on the long side and sent at low
# detail, a 1224x2992 poe2db page reached the model 209px wide, too small to read
# the address bar, and the model guessed "crypto casino domain" in 38% of runs.
# At 1536px and high detail the same image was never flagged and known scams
# were all still caught, for about 0.15s and 1,200 input tokens more per image.
DEFAULT_OPENAI_IMAGE_DETAIL = "high"
DEFAULT_OPENAI_MAX_IMAGE_DIM = 1536
# Scanning single-image posts from one account together only once they span
# two channels: spraying a scam looks like that, while someone sharing a few
# screenshots in one conversation rarely does. 1 also counts one channel.
DEFAULT_SPLIT_POST_MIN_CHANNELS = 2

MULTI_SERVER_ALLOWED_KEYS = {
    "openai_api_key",
    "openai_model",
    "openai_image_detail",
    "openai_max_image_dim",
    "min_image_count",
    "max_images_to_analyze",
    "parallel_image_classification",
    "action_high",
    "action_medium",
    "action_cooldown_s",
    "confidence_high",
    "confidence_medium",
    "mod_channel",
    "mod_role_id",
    "report_high",
    "report_cooldown_s",
    "message_processing_delay_s",
    "softban_delete_days",
    "hash_only_mode",
    "debug_logs",
    "download_timeout_s",
    "max_image_bytes",
    "channel_allowlist",
    "channel_ignorelist",
    "role_allowlist",
    "role_ignorelist",
    "full_scan_channels",
    "hash_role_ids",
    "split_post_min_channels",
    # Deprecated aliases (mapped to ignorelist at parse time)
    "channel_whitelist",
    "role_whitelist",
}


@dataclass(frozen=True)
class Settings:
    discord_token: str
    openai_api_key: str | None
    openai_model: str
    openai_image_detail: OpenAIImageDetail
    openai_max_image_dim: int
    min_image_count: int
    max_images_to_analyze: int
    parallel_image_classification: bool
    known_bad_hash_path: str
    action_high: ActionHigh
    action_medium: ActionMedium
    action_cooldown_s: float
    confidence_high: float
    confidence_medium: float
    mod_channel: str | None
    mod_role_id: int | None
    report_high: bool
    report_cooldown_s: float
    report_store_ttl_hours: int
    message_processing_delay_s: float
    softban_delete_days: int
    hash_only_mode: bool
    debug_logs: bool
    download_timeout_s: float
    max_image_bytes: int
    channel_allowlist: tuple[int, ...]
    channel_ignorelist: tuple[int, ...]
    role_allowlist: tuple[int, ...]
    role_ignorelist: tuple[int, ...]
    multi_server_config_path: str | None
    multi_server_config: dict[int, "SettingsOverrides"]
    full_scan_channels: tuple[int, ...] = ()
    hash_role_ids: tuple[int, ...] = ()
    split_post_min_channels: int = DEFAULT_SPLIT_POST_MIN_CHANNELS
    default_bad_hash_path: str = "data/default_bad_hashes.txt"


@dataclass(frozen=True)
class ResolvedSettings:
    discord_token: str
    openai_api_key: str | None
    openai_model: str
    openai_image_detail: OpenAIImageDetail
    openai_max_image_dim: int
    min_image_count: int
    max_images_to_analyze: int
    parallel_image_classification: bool
    action_high: ActionHigh
    action_medium: ActionMedium
    action_cooldown_s: float
    confidence_high: float
    confidence_medium: float
    mod_channel: str | None
    mod_role_id: int | None
    report_high: bool
    report_cooldown_s: float
    message_processing_delay_s: float
    softban_delete_days: int
    hash_only_mode: bool
    debug_logs: bool
    download_timeout_s: float
    max_image_bytes: int
    channel_allowlist: tuple[int, ...]
    channel_ignorelist: tuple[int, ...]
    role_allowlist: tuple[int, ...]
    role_ignorelist: tuple[int, ...]
    full_scan_channels: tuple[int, ...] = ()
    # Roles besides the mod role that may add hashes, through /add_hash and the
    # report card. Junior mods hold no kick or ban permission.
    hash_role_ids: tuple[int, ...] = ()
    # How many different channels one account's recent single-image posts must
    # span before they are scanned together. 1 counts posts in one channel too;
    # 0 turns the rule off.
    split_post_min_channels: int = DEFAULT_SPLIT_POST_MIN_CHANNELS


@dataclass(frozen=True)
class SettingsOverrides:
    openai_api_key: str | None | object = UNSET
    openai_model: str | None | object = UNSET
    openai_image_detail: str | None | object = UNSET
    openai_max_image_dim: int | None | object = UNSET
    min_image_count: int | None | object = UNSET
    max_images_to_analyze: int | None | object = UNSET
    parallel_image_classification: bool | None | object = UNSET
    action_high: ActionHigh | None | object = UNSET
    action_medium: ActionMedium | None | object = UNSET
    action_cooldown_s: float | None | object = UNSET
    confidence_high: float | None | object = UNSET
    confidence_medium: float | None | object = UNSET
    mod_channel: str | None | object = UNSET
    mod_role_id: int | None | object = UNSET
    report_high: bool | None | object = UNSET
    report_cooldown_s: float | None | object = UNSET
    message_processing_delay_s: float | None | object = UNSET
    softban_delete_days: int | None | object = UNSET
    hash_only_mode: bool | None | object = UNSET
    debug_logs: bool | None | object = UNSET
    download_timeout_s: float | None | object = UNSET
    max_image_bytes: int | None | object = UNSET
    channel_allowlist: tuple[int, ...] | None | object = UNSET
    channel_ignorelist: tuple[int, ...] | None | object = UNSET
    role_allowlist: tuple[int, ...] | None | object = UNSET
    role_ignorelist: tuple[int, ...] | None | object = UNSET
    full_scan_channels: tuple[int, ...] | None | object = UNSET
    hash_role_ids: tuple[int, ...] | None | object = UNSET
    split_post_min_channels: int | None | object = UNSET


def _env(name: str, default: str) -> str:
    value = os.getenv(name)
    if value is None:
        return default
    return value


def _env_optional(name: str) -> str | None:
    return os.getenv(name)


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None:
        return default
    return int(value)


def _env_float(name: str, default: float) -> float:
    value = os.getenv(name)
    if value is None:
        return default
    return float(value)


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.lower() in {"1", "true", "yes", "on"}


def _parse_action_high(value: str) -> ActionHigh:
    if value not in {"kick", "ban", "softban", "report_only"}:
        raise ValueError("ACTION_HIGH must be 'kick', 'ban', 'softban', or 'report_only'")
    return cast(ActionHigh, value)


def _parse_action_medium(value: str) -> ActionMedium:
    if value not in {"delete_and_report", "delete_only"}:
        raise ValueError("ACTION_MEDIUM must be 'delete_and_report' or 'delete_only'")
    return cast(ActionMedium, value)


def _parse_openai_image_detail(value: str) -> OpenAIImageDetail:
    normalized = value.lower()
    if normalized not in {"low", "high"}:
        raise ValueError("OPENAI_IMAGE_DETAIL must be 'low' or 'high'")
    return cast(OpenAIImageDetail, normalized)


def _parse_multi_server_overrides(payload: dict[str, Any]) -> SettingsOverrides:
    if "action_high" in payload and not isinstance(payload["action_high"], str):
        raise ValueError("action_high must be a string")
    if "action_medium" in payload and not isinstance(payload["action_medium"], str):
        raise ValueError("action_medium must be a string")
    return SettingsOverrides(
        openai_api_key=_as_optional_str(payload.get("openai_api_key", UNSET)),
        openai_model=_as_optional_str(payload.get("openai_model", UNSET)),
        openai_image_detail=_as_optional_str(payload.get("openai_image_detail", UNSET)),
        openai_max_image_dim=_as_optional_int(payload.get("openai_max_image_dim", UNSET)),
        min_image_count=_as_optional_int(payload.get("min_image_count", UNSET)),
        max_images_to_analyze=_as_optional_int(payload.get("max_images_to_analyze", UNSET)),
        parallel_image_classification=_as_optional_bool(
            payload.get("parallel_image_classification", UNSET)
        ),
        action_high=_as_optional_action_high(payload.get("action_high", UNSET)),
        action_medium=_as_optional_action_medium(payload.get("action_medium", UNSET)),
        action_cooldown_s=_as_optional_float(payload.get("action_cooldown_s", UNSET)),
        confidence_high=_as_optional_float(payload.get("confidence_high", UNSET)),
        confidence_medium=_as_optional_float(payload.get("confidence_medium", UNSET)),
        mod_channel=_as_optional_str(payload.get("mod_channel", UNSET)),
        mod_role_id=_as_optional_int(payload.get("mod_role_id", UNSET)),
        report_high=_as_optional_bool(payload.get("report_high", UNSET)),
        report_cooldown_s=_as_optional_float(payload.get("report_cooldown_s", UNSET)),
        message_processing_delay_s=_as_optional_float(payload.get("message_processing_delay_s", UNSET)),
        softban_delete_days=_as_optional_int(payload.get("softban_delete_days", UNSET)),
        hash_only_mode=_as_optional_bool(payload.get("hash_only_mode", UNSET)),
        debug_logs=_as_optional_bool(payload.get("debug_logs", UNSET)),
        download_timeout_s=_as_optional_float(payload.get("download_timeout_s", UNSET)),
        max_image_bytes=_as_optional_int(payload.get("max_image_bytes", UNSET)),
        channel_allowlist=_as_optional_int_tuple(
            "channel_allowlist", payload.get("channel_allowlist", UNSET),
        ),
        channel_ignorelist=_as_optional_int_tuple(
            "channel_ignorelist",
            _first_set(payload, "channel_ignorelist", "channel_whitelist"),
        ),
        role_allowlist=_as_optional_int_tuple(
            "role_allowlist", payload.get("role_allowlist", UNSET),
        ),
        role_ignorelist=_as_optional_int_tuple(
            "role_ignorelist",
            _first_set(payload, "role_ignorelist", "role_whitelist"),
        ),
        full_scan_channels=_as_optional_int_tuple(
            "full_scan_channels", payload.get("full_scan_channels", UNSET),
        ),
        hash_role_ids=_as_optional_int_tuple(
            "hash_role_ids", payload.get("hash_role_ids", UNSET),
        ),
        split_post_min_channels=_as_optional_int(payload.get("split_post_min_channels", UNSET)),
    )


def _as_optional_str(value: Any) -> str | None | object:
    if value is UNSET:
        return UNSET
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return str(value)


def _as_optional_int(value: Any) -> int | None | object:
    if value is UNSET:
        return UNSET
    if value is None:
        return None
    return int(value)


def _as_optional_float(value: Any) -> float | None | object:
    if value is UNSET:
        return UNSET
    if value is None:
        return None
    return float(value)


def _as_optional_bool(value: Any) -> bool | None | object:
    if value is UNSET:
        return UNSET
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _as_optional_int_tuple(name: str, value: Any) -> tuple[int, ...] | None | object:
    if value is UNSET:
        return UNSET
    if value is None:
        return None
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{name} must be a list of ids")
    return tuple(int(item) for item in value)


def _env_int_tuple(name: str) -> tuple[int, ...]:
    raw = os.getenv(name)
    if not raw:
        return ()
    return tuple(int(part) for part in (p.strip() for p in raw.split(",")) if part)


def _first_set(payload: dict[str, Any], *keys: str) -> Any:
    """Return the value of the first key present in *payload*, or ``UNSET``."""
    for key in keys:
        if key in payload:
            return payload[key]
    return UNSET


def _as_optional_action_high(value: Any) -> ActionHigh | None | object:
    if value is UNSET:
        return UNSET
    if value is None:
        return None
    return _parse_action_high(str(value))


def _as_optional_action_medium(value: Any) -> ActionMedium | None | object:
    if value is UNSET:
        return UNSET
    if value is None:
        return None
    return _parse_action_medium(str(value))


def _load_multi_server_config(path: str | None) -> dict[int, SettingsOverrides]:
    if not path:
        return {}
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("MULTI_SERVER_CONFIG_PATH must point to a JSON object")
    config: dict[int, SettingsOverrides] = {}
    for key, value in payload.items():
        if not isinstance(key, str) or not key.isdigit():
            raise ValueError("Guild ids in multi server config must be string numbers")
        if not isinstance(value, dict):
            raise ValueError(f"Config for guild {key} must be an object")
        unknown_keys = sorted(set(value.keys()) - MULTI_SERVER_ALLOWED_KEYS)
        if unknown_keys:
            raise ValueError(
                f"Unknown keys in multi server config for guild {key}: {', '.join(unknown_keys)}"
            )
        config[int(key)] = _parse_multi_server_overrides(value)
    return config


def _resolve_value(override: Any | object, fallback: Any) -> Any:
    return fallback if override is UNSET else override


def _resolve_required(name: str, override: Any | object, fallback: Any) -> Any:
    if override is UNSET:
        return fallback
    if override is None:
        raise ValueError(f"{name} cannot be null")
    return override


def resolve_settings(base: Settings, guild_id: int) -> ResolvedSettings:
    overrides = base.multi_server_config.get(guild_id)
    if not overrides:
        return ResolvedSettings(
            discord_token=base.discord_token,
            openai_api_key=base.openai_api_key,
            openai_model=base.openai_model,
            openai_image_detail=base.openai_image_detail,
            openai_max_image_dim=base.openai_max_image_dim,
            min_image_count=base.min_image_count,
            max_images_to_analyze=base.max_images_to_analyze,
            parallel_image_classification=base.parallel_image_classification,
            action_high=base.action_high,
            action_medium=base.action_medium,
            action_cooldown_s=base.action_cooldown_s,
            confidence_high=base.confidence_high,
            confidence_medium=base.confidence_medium,
            mod_channel=base.mod_channel,
            mod_role_id=base.mod_role_id,
            report_high=base.report_high,
            report_cooldown_s=base.report_cooldown_s,
            message_processing_delay_s=base.message_processing_delay_s,
            softban_delete_days=base.softban_delete_days,
            hash_only_mode=base.hash_only_mode,
            debug_logs=base.debug_logs,
            download_timeout_s=base.download_timeout_s,
            max_image_bytes=base.max_image_bytes,
            channel_allowlist=base.channel_allowlist,
            channel_ignorelist=base.channel_ignorelist,
            role_allowlist=base.role_allowlist,
            role_ignorelist=base.role_ignorelist,
            full_scan_channels=base.full_scan_channels,
            hash_role_ids=base.hash_role_ids,
            split_post_min_channels=base.split_post_min_channels,
        )

    action_high = base.action_high
    if overrides.action_high is not UNSET:
        action_high = cast(ActionHigh, _resolve_required("action_high", overrides.action_high, base.action_high))

    action_medium = base.action_medium
    if overrides.action_medium is not UNSET:
        action_medium = cast(ActionMedium, _resolve_required("action_medium", overrides.action_medium, base.action_medium))

    return ResolvedSettings(
        discord_token=base.discord_token,
        openai_api_key=_resolve_value(overrides.openai_api_key, base.openai_api_key),
        openai_model=_resolve_required("openai_model", overrides.openai_model, base.openai_model),
        openai_image_detail=_parse_openai_image_detail(
            _resolve_required(
                "openai_image_detail",
                overrides.openai_image_detail,
                base.openai_image_detail,
            )
        ),
        openai_max_image_dim=_resolve_required(
            "openai_max_image_dim",
            overrides.openai_max_image_dim,
            base.openai_max_image_dim,
        ),
        min_image_count=_resolve_required("min_image_count", overrides.min_image_count, base.min_image_count),
        max_images_to_analyze=_resolve_required(
            "max_images_to_analyze",
            overrides.max_images_to_analyze,
            base.max_images_to_analyze,
        ),
        parallel_image_classification=_resolve_required(
            "parallel_image_classification",
            overrides.parallel_image_classification,
            base.parallel_image_classification,
        ),
        action_high=action_high,
        action_medium=action_medium,
        action_cooldown_s=_resolve_required(
            "action_cooldown_s",
            overrides.action_cooldown_s,
            base.action_cooldown_s,
        ),
        confidence_high=_resolve_required(
            "confidence_high",
            overrides.confidence_high,
            base.confidence_high,
        ),
        confidence_medium=_resolve_required(
            "confidence_medium",
            overrides.confidence_medium,
            base.confidence_medium,
        ),
        mod_channel=_resolve_required("mod_channel", overrides.mod_channel, base.mod_channel),
        mod_role_id=_resolve_required("mod_role_id", overrides.mod_role_id, base.mod_role_id),
        report_high=_resolve_required("report_high", overrides.report_high, base.report_high),
        report_cooldown_s=_resolve_required(
            "report_cooldown_s",
            overrides.report_cooldown_s,
            base.report_cooldown_s,
        ),
        message_processing_delay_s=_resolve_required(
            "message_processing_delay_s",
            overrides.message_processing_delay_s,
            base.message_processing_delay_s,
        ),
        softban_delete_days=_resolve_required(
            "softban_delete_days",
            overrides.softban_delete_days,
            base.softban_delete_days,
        ),
        hash_only_mode=_resolve_required("hash_only_mode", overrides.hash_only_mode, base.hash_only_mode),
        debug_logs=_resolve_required("debug_logs", overrides.debug_logs, base.debug_logs),
        download_timeout_s=_resolve_required(
            "download_timeout_s",
            overrides.download_timeout_s,
            base.download_timeout_s,
        ),
        max_image_bytes=_resolve_required(
            "max_image_bytes",
            overrides.max_image_bytes,
            base.max_image_bytes,
        ),
        channel_allowlist=_resolve_required(
            "channel_allowlist",
            overrides.channel_allowlist,
            base.channel_allowlist,
        ),
        channel_ignorelist=_resolve_required(
            "channel_ignorelist",
            overrides.channel_ignorelist,
            base.channel_ignorelist,
        ),
        role_allowlist=_resolve_required(
            "role_allowlist",
            overrides.role_allowlist,
            base.role_allowlist,
        ),
        role_ignorelist=_resolve_required(
            "role_ignorelist",
            overrides.role_ignorelist,
            base.role_ignorelist,
        ),
        full_scan_channels=_resolve_required(
            "full_scan_channels",
            overrides.full_scan_channels,
            base.full_scan_channels,
        ),
        hash_role_ids=_resolve_required(
            "hash_role_ids",
            overrides.hash_role_ids,
            base.hash_role_ids,
        ),
        split_post_min_channels=_resolve_required(
            "split_post_min_channels",
            overrides.split_post_min_channels,
            base.split_post_min_channels,
        ),
    )


def load_settings() -> Settings:
    discord_token = _env_optional("DISCORD_TOKEN")
    openai_api_key = _env_optional("OPENAI_API_KEY")
    if not discord_token:
        raise ValueError("DISCORD_TOKEN is required")

    multi_server_config_path = _env_optional("MULTI_SERVER_CONFIG_PATH")

    action_high = _parse_action_high(_env("ACTION_HIGH", "softban"))
    action_medium = _parse_action_medium(_env("ACTION_MEDIUM", "delete_and_report"))

    mod_role_value = _env_optional("MOD_ROLE_ID")

    if not multi_server_config_path and not _env_optional("MOD_CHANNEL"):
        raise ValueError("MOD_CHANNEL is required")
    if not multi_server_config_path and not mod_role_value:
        raise ValueError("MOD_ROLE_ID is required")

    multi_server_config = _load_multi_server_config(multi_server_config_path)

    return Settings(
        discord_token=discord_token,
        openai_api_key=openai_api_key,
        openai_model=_env("OPENAI_MODEL", DEFAULT_OPENAI_MODEL),
        openai_image_detail=_parse_openai_image_detail(_env("OPENAI_IMAGE_DETAIL", DEFAULT_OPENAI_IMAGE_DETAIL)),
        openai_max_image_dim=_env_int("OPENAI_MAX_IMAGE_DIM", DEFAULT_OPENAI_MAX_IMAGE_DIM),
        min_image_count=_env_int("MIN_IMAGE_COUNT", 3),
        max_images_to_analyze=_env_int("MAX_IMAGES_TO_ANALYZE", 10),
        parallel_image_classification=_env_bool("PARALLEL_IMAGE_CLASSIFICATION", True),
        known_bad_hash_path=_env("KNOWN_BAD_HASH_PATH", "data/bad_hashes.txt"),
        action_high=action_high,
        action_medium=action_medium,
        action_cooldown_s=_env_float("ACTION_COOLDOWN_S", 60.0),
        confidence_high=_env_float("CONFIDENCE_HIGH", 0.85),
        confidence_medium=_env_float("CONFIDENCE_MEDIUM", 0.65),
        mod_channel=_env_optional("MOD_CHANNEL"),
        mod_role_id=int(mod_role_value) if mod_role_value else None,
        report_high=_env_bool("REPORT_HIGH", True),
        report_cooldown_s=_env_float("REPORT_COOLDOWN_S", 20.0),
        report_store_ttl_hours=_env_int("REPORT_STORE_TTL_HOURS", 168),
        message_processing_delay_s=_env_float("MESSAGE_PROCESSING_DELAY_S", 0.0),
        softban_delete_days=_env_int("SOFTBAN_DELETE_DAYS", 1),
        hash_only_mode=_env_bool("HASH_ONLY_MODE", False),
        debug_logs=_env_bool("DEBUG_LOGS", False),
        download_timeout_s=_env_float("DOWNLOAD_TIMEOUT_S", 8.0),
        max_image_bytes=_env_int("MAX_IMAGE_BYTES", 25_000_000),
        channel_allowlist=_env_int_tuple("CHANNEL_ALLOWLIST"),
        channel_ignorelist=_env_int_tuple("CHANNEL_IGNORELIST") or _env_int_tuple("CHANNEL_WHITELIST"),
        role_allowlist=_env_int_tuple("ROLE_ALLOWLIST"),
        role_ignorelist=_env_int_tuple("ROLE_IGNORELIST") or _env_int_tuple("ROLE_WHITELIST"),
        multi_server_config_path=multi_server_config_path,
        multi_server_config=multi_server_config,
        full_scan_channels=_env_int_tuple("FULL_SCAN_CHANNELS"),
        hash_role_ids=_env_int_tuple("HASH_ROLE_IDS"),
        split_post_min_channels=_env_int("SPLIT_POST_MIN_CHANNELS", DEFAULT_SPLIT_POST_MIN_CHANNELS),
        default_bad_hash_path=_env("DEFAULT_BAD_HASH_PATH", "data/default_bad_hashes.txt"),
    )
