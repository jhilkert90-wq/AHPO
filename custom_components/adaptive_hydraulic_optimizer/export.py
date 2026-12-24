"""Data export: collects the recorder history and the learned state, offers it as a download."""
from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from aiohttp import web
from homeassistant.components import persistent_notification
from homeassistant.components.http import HomeAssistantView
from homeassistant.components.http.auth import async_sign_path
from homeassistant.components.recorder import get_instance, history
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN, OPTIONAL_ENTITY_KEYS, OUTPUT_ENTITY_KEYS, REQUIRED_ENTITY_KEYS
from .core.export_archive import write_archive
from .decision_log import decision_log_path
from .diagnostics import async_get_config_entry_diagnostics

_LOGGER = logging.getLogger(__name__)

EXPORT_DIRECTORY = "ahpo_export"  # inside the config directory, deliberately not in www/
EXPORT_URL = f"/api/{DOMAIN}/export/{{entry_id}}"
LINK_VALIDITY = timedelta(hours=24)
_VIEW_REGISTERED = f"{DOMAIN}_export_view"


def export_path(hass: HomeAssistant, entry_id: str) -> Path:
    """The latest export of one config entry; a new export replaces it."""
    return Path(hass.config.path(EXPORT_DIRECTORY, f"ahpo_export_{entry_id}.zip"))


def async_register_view(hass: HomeAssistant) -> None:
    """Register the download view once per Home Assistant run."""
    if not hass.data.get(_VIEW_REGISTERED):
        hass.http.register_view(AhpoExportView())
        hass.data[_VIEW_REGISTERED] = True


class AhpoExportView(HomeAssistantView):
    """Serves the latest export; needs a login or a signed link."""

    url = EXPORT_URL
    name = f"api:{DOMAIN}:export"

    async def get(self, request: web.Request, entry_id: str) -> web.StreamResponse:
        hass: HomeAssistant = request.app["hass"]
        if entry_id not in hass.data.get(DOMAIN, {}):
            return web.Response(status=404)
        path = export_path(hass, entry_id)
        if not await hass.async_add_executor_job(path.exists):
            return web.Response(status=404)
        created = await hass.async_add_executor_job(lambda: path.stat().st_mtime)
        name = f"ahpo_export_{datetime.fromtimestamp(created):%Y-%m-%d_%H%M}.zip"
        return web.FileResponse(
            path, headers={"Content-Disposition": f'attachment; filename="{name}"'}
        )


def _signals(hass: HomeAssistant, entry: ConfigEntry, entity_map: dict[str, Any]) -> dict[str, str]:
    """Map entity ids to stable signal names for the mapped inputs and AHPO's own entities."""
    signals: dict[str, str] = {}
    for registered in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        signals[registered.entity_id] = f"output.{registered.unique_id.removeprefix(entry.entry_id + '_')}"
    for key in (*OUTPUT_ENTITY_KEYS, *OPTIONAL_ENTITY_KEYS, *REQUIRED_ENTITY_KEYS):
        if entity_id := entity_map.get(key):
            signals[entity_id] = f"input.{key}"
    return signals


def _read_history(
    hass: HomeAssistant, signals: dict[str, str], start: datetime, end: datetime
) -> Iterator[tuple[datetime, str, str]]:
    """Yield all state changes in time order, one day at a time to limit the memory use."""
    day_start = start
    while day_start < end:
        day_end = min(end, day_start + timedelta(days=1))
        states = history.get_significant_states(
            hass,
            day_start,
            day_end,
            list(signals),
            include_start_time_state=day_start == start,
            significant_changes_only=False,
            no_attributes=True,
        )
        yield from sorted(
            (max(state.last_updated, day_start).astimezone(timezone.utc), signals[entity_id], state.state)
            for entity_id, changes in states.items()
            for state in changes
        )
        day_start = day_end


async def async_export(hass: HomeAssistant, entry: ConfigEntry, days: int) -> int:
    """Build the export and notify the user with a download link; returns the row count."""
    data = hass.data[DOMAIN][entry.entry_id]
    notification_id = f"{DOMAIN}_export_{entry.entry_id}"
    if data.get("export_running"):
        return 0
    data["export_running"] = True
    try:
        end = datetime.now(timezone.utc)
        start = end - timedelta(days=days)
        diagnostics = await async_get_config_entry_diagnostics(hass, entry)
        signals = _signals(hass, entry, diagnostics["entity_mapping"])
        state = {"exported_at": end.isoformat(), "days": days, "signals": signals, **diagnostics}
        path = export_path(hass, entry.entry_id)
        rows = await get_instance(hass).async_add_executor_job(
            lambda: write_archive(
                path,
                _read_history(hass, signals, start, end),
                state,
                decision_log_path(hass, entry.entry_id),
            )
        )
    except Exception:
        _LOGGER.exception("AHPO data export failed")
        persistent_notification.async_create(
            hass,
            "Der Export ist fehlgeschlagen. Details stehen im Home-Assistant-Protokoll.",
            "AHPO-Datenexport",
            notification_id,
        )
        raise
    finally:
        data["export_running"] = False

    link = async_sign_path(
        hass, EXPORT_URL.format(entry_id=entry.entry_id), LINK_VALIDITY, use_content_user=True
    )
    # target=_blank: otherwise the frontend treats the link as one of its own pages.
    persistent_notification.async_create(
        hass,
        f"{rows} Messwerte aus den letzten {days} Tagen sind bereit.\n\n"
        f'<a href="{link}" target="_blank">ZIP herunterladen</a> (24 Stunden gültig)\n\n'
        f"Datei auf dem Server: `{EXPORT_DIRECTORY}/{path.name}`",
        "AHPO-Datenexport",
        notification_id,
    )
    return rows
