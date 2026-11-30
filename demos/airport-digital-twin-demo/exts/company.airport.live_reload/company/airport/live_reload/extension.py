from __future__ import annotations

import time
import asyncio
from pathlib import Path

import carb
import omni.ext
import omni.client
import omni.kit.app
import omni.kit.async_engine
import omni.ui as ui
import omni.usd
from pxr import Sdf

from .nucleus import package_manifest, validate_nucleus_url
from .feedback import feedback_payload, post_feedback
from .acl_audit import access_name, compare as compare_acl, department_base_url, expected_plan, post_report
from .watcher import FileChangeDetector, find_default_session_layer


SETTING_ROOT = "/exts/company.airport.live_reload"


class AirportLiveReloadExtension(omni.ext.IExt):
    def on_startup(self, ext_id):
        self._ext_id = ext_id
        self._settings = carb.settings.get_settings()
        configured = self._settings.get_as_string(f"{SETTING_ROOT}/sessionLayer")
        default_path = find_default_session_layer(Path(__file__))
        self._path = Path(configured).expanduser().resolve() if configured else default_path
        self._project_root = next(parent for parent in Path(__file__).resolve().parents if (parent / "usd").is_dir())
        self._nucleus_url = self._settings.get_as_string(f"{SETTING_ROOT}/nucleusUrl").strip()
        self._detector = FileChangeDetector(self._path)
        self._elapsed = 0.0
        self._reload_count = 0
        self._last_status = "等待檔案變更"
        self._remote_subscription = None
        self._pending_remote_reload = False
        self._stage_snapshot = None
        self._feedback_pending = False
        self._subscription = omni.kit.app.get_app().get_update_event_stream().create_subscription_to_pop(
            self._on_update, name="airport-live-session-watcher"
        )
        self._build_window()
        self._configure_nucleus_subscription()
        self._set_status("WATCHING", str(self._path))
        carb.log_info(f"[{ext_id}] Watching {self._path}")

    def on_shutdown(self):
        self._subscription = None
        if self._remote_subscription:
            self._remote_subscription.stop()
        self._remote_subscription = None
        self._window = None

    def _build_window(self):
        self._window = ui.Window("Airport Live Reload", width=520, height=405)
        with self._window.frame:
            with ui.VStack(spacing=8, height=0):
                ui.Label("OPENUSD SESSION WATCHER", style={"color": 0xFFE6D450, "font_size": 13})
                self._state_label = ui.Label("STARTING")
                self._detail_label = ui.Label(str(self._path), word_wrap=True, height=42)
                self._count_label = ui.Label("Reloads: 0")
                with ui.HStack(height=30, spacing=8):
                    ui.Button("Reload now", clicked_fn=self._manual_reload)
                    ui.Button("Open session stage", clicked_fn=self._open_session_stage)
                ui.Spacer(height=4)
                ui.Label("NUCLEUS SHARED TARGET", style={"color": 0xFF45BDF5, "font_size": 12})
                self._nucleus_label = ui.Label(self._nucleus_url or "Not configured", word_wrap=True, height=34)
                self._nucleus_state = ui.Label("LOCAL ONLY")
                with ui.HStack(height=30, spacing=8):
                    ui.Button("Publish USD package", clicked_fn=self._publish_package_clicked)
                    ui.Button("Open shared stage", clicked_fn=self._open_nucleus_stage)
                with ui.HStack(height=30, spacing=8):
                    ui.Button("Audit Nucleus ACLs", clicked_fn=self._audit_acls_clicked)
                    self._acl_state = ui.Label("ACL AUDIT NOT RUN")
                self._feedback_state = ui.Label("WEB FEEDBACK READY")
                ui.Label("The watcher reloads only the target Sdf layer. Keep the session layer in the active stage stack.", word_wrap=True, height=42)

    def _on_update(self, event):
        if not self._settings.get_as_bool(f"{SETTING_ROOT}/enabled"):
            return
        dt = float((event.payload or {}).get("dt", 0.0))
        if self._pending_remote_reload:
            self._pending_remote_reload = False
            self._reload_identifier(self._nucleus_url, "REMOTE LAYER RELOADED")
        self._elapsed += dt
        interval = max(0.1, self._settings.get_as_float(f"{SETTING_ROOT}/pollIntervalSeconds") or 0.5)
        if self._elapsed < interval:
            return
        self._elapsed = 0.0
        result = self._detector.sample()
        if result == "changed":
            self._reload_layer()
            if self._settings.get_as_bool(f"{SETTING_ROOT}/publishToNucleus") and self._nucleus_url:
                omni.kit.async_engine.run_coroutine(self._publish_live_layer())
        elif result == "missing" and self._last_status != "FILE MISSING":
            self._set_status("FILE MISSING", str(self._path))
        self._check_stage_feedback()

    def _reload_layer(self):
        return self._reload_identifier(str(self._path), "LAYER RELOADED")

    def _reload_identifier(self, identifier, success_state):
        layer = Sdf.Layer.Find(identifier) or Sdf.Layer.FindOrOpen(identifier)
        if not layer:
            self._set_status("RELOAD ERROR", f"Unable to open {identifier}")
            return False
        try:
            if not layer.Reload(True):
                self._set_status("RELOAD ERROR", "Sdf layer reload returned false")
                return False
            self._reload_count += 1
            self._set_status(success_state, f"{time.strftime('%H:%M:%S')} · {identifier}")
            self._count_label.text = f"Reloads: {self._reload_count}"
            carb.log_info(f"[Airport Live Reload] Reloaded {identifier}")
            return True
        except Exception as exc:
            self._set_status("RELOAD ERROR", str(exc))
            carb.log_error(f"[Airport Live Reload] {exc}")
            return False

    def _manual_reload(self):
        self._detector.sample()
        self._reload_layer()

    def _open_session_stage(self):
        if not self._path.exists():
            self._set_status("FILE MISSING", str(self._path))
            return
        omni.usd.get_context().open_stage(str(self._path))
        self._set_status("OPENING STAGE", str(self._path))

    def _configure_nucleus_subscription(self):
        if not self._nucleus_url or not self._settings.get_as_bool(f"{SETTING_ROOT}/subscribeToNucleus"):
            return
        try:
            self._nucleus_url = validate_nucleus_url(self._nucleus_url)
            self._remote_subscription = omni.client.stat_subscribe_with_callback(
                self._nucleus_url, self._on_remote_stat, self._on_remote_change
            )
            self._set_nucleus_status("CONNECTING")
        except ValueError as exc:
            self._set_nucleus_status(f"CONFIG ERROR · {exc}")

    def _on_remote_stat(self, result, entry):
        state = "CONNECTED" if result == omni.client.Result.OK else f"UNAVAILABLE · {omni.client.get_result_string(result)}"
        self._set_nucleus_status(state)

    def _on_remote_change(self, result, event, entry):
        if result == omni.client.Result.OK:
            self._pending_remote_reload = True
            self._set_nucleus_status(f"REMOTE UPDATE · {getattr(entry, 'version', '')}")
        else:
            self._set_nucleus_status(f"SUBSCRIPTION ERROR · {omni.client.get_result_string(result)}")

    async def _publish_live_layer(self):
        try:
            url = validate_nucleus_url(self._nucleus_url)
            result, info = await omni.client.write_file_ex_async(url, self._path.read_bytes(), "Airport digital twin live sync")
            if result != omni.client.Result.OK:
                raise RuntimeError(omni.client.get_result_string(result))
            self._set_nucleus_status(f"PUBLISHED · {getattr(info, 'version', '')}")
        except Exception as exc:
            self._set_nucleus_status(f"PUBLISH ERROR · {exc}")

    def _publish_package_clicked(self):
        if not self._nucleus_url:
            self._set_nucleus_status("CONFIGURE nucleusUrl FIRST")
            return
        omni.kit.async_engine.run_coroutine(self._publish_package())

    async def _publish_package(self):
        try:
            base = validate_nucleus_url(self._nucleus_url)
            for source, relative_target in package_manifest(self._project_root):
                target = omni.client.combine_urls(base, relative_target)
                result, _ = await omni.client.write_file_ex_async(target, source.read_bytes(), "Airport digital twin package publish")
                if result != omni.client.Result.OK:
                    raise RuntimeError(f"{relative_target}: {omni.client.get_result_string(result)}")
            self._set_nucleus_status("PACKAGE PUBLISHED")
        except Exception as exc:
            self._set_nucleus_status(f"PACKAGE ERROR · {exc}")

    def _open_nucleus_stage(self):
        try:
            url = validate_nucleus_url(self._nucleus_url)
        except ValueError as exc:
            self._set_nucleus_status(f"CONFIG ERROR · {exc}")
            return
        omni.usd.get_context().open_stage(url)
        self._set_nucleus_status("OPENING SHARED STAGE")

    def _audit_acls_clicked(self):
        if not self._nucleus_url:
            self._acl_state.text="CONFIGURE nucleusUrl FIRST"; return
        self._acl_state.text="ACL AUDIT READING"
        omni.kit.async_engine.run_coroutine(self._audit_acls())

    async def _audit_acls(self):
        try:
            base=department_base_url(self._nucleus_url,self._settings.get_as_string(f"{SETTING_ROOT}/aclBaseUrl"))
            plan=expected_plan(self._project_root,base); observations=[]
            for expected in plan["entries"]:
                result, entries=await omni.client.get_acls_async(expected["url"])
                if result != omni.client.Result.OK:
                    observations.append({"url":expected["url"],"error":omni.client.get_result_string(result)}); continue
                observations.append({"url":expected["url"],"acl":[{"group":entry.name,"access":access_name(entry.access,omni.client.AccessFlags)} for entry in entries]})
            group_observations=[]
            for group in plan["groups"]:
                result, members=await omni.client.get_group_users_async(base,group)
                if result == omni.client.Result.OK: group_observations.append({"group":group,"members":list(members)})
                else: group_observations.append({"group":group,"error":omni.client.get_result_string(result)})
            report=compare_acl(plan,observations,group_observations)
            bridge=self._settings.get_as_string(f"{SETTING_ROOT}/webBridgeUrl") or "http://127.0.0.1:8765"
            loop=asyncio.get_running_loop(); await loop.run_in_executor(None,post_report,bridge,report)
            summary=report["summary"]; self._acl_state.text=f"ACL {report['overall']} · OK {summary['match']} · REVIEW {summary['missing']+summary['excess']} · ERR {summary['errors']}"
        except Exception as exc:
            self._acl_state.text=f"ACL AUDIT ERROR · {exc}"; carb.log_error(f"[Airport ACL Audit] {exc}")

    def _set_nucleus_status(self, value):
        if getattr(self, "_nucleus_state", None):
            self._nucleus_state.text = value
        carb.log_info(f"[Airport Nucleus] {value}")

    def _capture_stage_state(self):
        stage = omni.usd.get_context().get_stage()
        if not stage: return None
        airport = stage.GetPrimAtPath("/Airport")
        if not airport: return None
        def value(prim, name, default=None):
            attribute = prim.GetAttribute(name)
            result = attribute.Get() if attribute else None
            return default if result is None else result
        state = {
            "time": int(value(airport,"live:timeCode",0)), "loadPercent": int(value(airport,"live:passengerLoadPercent",150)),
            "phase": str(value(airport,"live:phase","baseline")), "gates":{}, "aircraft":{}
        }
        for gate in ("A1","A2","A3","A4"):
            prim=stage.GetPrimAtPath(f"/Airport/Gates/{gate}")
            if prim: state["gates"][gate]={"closed":bool(value(prim,"operations:closed",False)),"conflict":bool(value(prim,"live:conflict",False))}
        for flight in ("FO101","FO202","FO303","FO404"):
            prim=stage.GetPrimAtPath(f"/Airport/Aircraft/{flight}")
            if not prim: continue
            position=value(prim,"xformOp:translate")
            assigned=value(prim,"operations:assignedGate")
            state["aircraft"][flight]={"assignedGate":str(assigned) if assigned is not None else None,"position":[float(v) for v in position] if position is not None else None}
        return state

    def _check_stage_feedback(self):
        if not self._settings.get_as_bool(f"{SETTING_ROOT}/feedbackEnabled") or self._feedback_pending: return
        current=self._capture_stage_state()
        if current is None: return
        if self._stage_snapshot is None:
            self._stage_snapshot=current; return
        payload=feedback_payload(self._settings.get_as_string(f"{SETTING_ROOT}/airportId") or "TPE",self._stage_snapshot,current,self._settings.get_as_string(f"{SETTING_ROOT}/role") or "operations")
        self._stage_snapshot=current
        if not payload["changes"]: return
        self._feedback_pending=True
        omni.kit.async_engine.run_coroutine(self._send_feedback(payload))

    async def _send_feedback(self, payload):
        try:
            base=self._settings.get_as_string(f"{SETTING_ROOT}/webBridgeUrl") or "http://127.0.0.1:8765"
            loop=asyncio.get_running_loop(); result=await loop.run_in_executor(None,post_feedback,base,payload)
            self._feedback_state.text=f"WEB ACK · REV {result.get('revision','?')}"
        except Exception as exc:
            self._feedback_state.text=f"WEB FEEDBACK ERROR · {exc}"
            carb.log_error(f"[Airport Feedback] {exc}")
        finally:
            self._feedback_pending=False

    def _set_status(self, state, detail):
        self._last_status = state
        if getattr(self, "_state_label", None):
            self._state_label.text = state
            self._detail_label.text = detail
