#!/usr/bin/env python3
__author__ = 'Thomas Funk'
__coauthors__ = 'Github Copilot & Gemini'
__date__ = "2026/03/21"
__version__ = "0.2.0"

import argparse
import atexit
import configparser
import math
import mmap
import os
import json
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback

import cairo
from pywayland.client import Display

sys.path.append(os.path.join(os.path.dirname(__file__), 'protocols'))

from protocols.wayland.wl_compositor import WlCompositor
from protocols.wayland.wl_output import WlOutput
from protocols.wayland.wl_pointer import WlPointer
from protocols.wayland.wl_registry import WlRegistry
from protocols.wayland.wl_seat import WlSeat
from protocols.wayland.wl_shm import WlShm
from protocols.wayland.zwlr_layer_shell_v1 import ZwlrLayerShellV1
from protocols.wayland.zwlr_layer_surface_v1 import ZwlrLayerSurfaceV1

DEFAULT_CONFIG_PATH = os.path.join(os.path.dirname(__file__), 'hcorners.conf')
DEFAULT_LOG_PATH = os.path.join(os.path.dirname(__file__), 'startlog.txt')
DEFAULT_NSD_SOCKET_PATH = '/tmp/nsd.sock'

CORNER_ANCHORS = {
    'top_left': int(ZwlrLayerSurfaceV1.anchor.top | ZwlrLayerSurfaceV1.anchor.left),
    'top_right': int(ZwlrLayerSurfaceV1.anchor.top | ZwlrLayerSurfaceV1.anchor.right),
    'bottom_left': int(ZwlrLayerSurfaceV1.anchor.bottom | ZwlrLayerSurfaceV1.anchor.left),
    'bottom_right': int(ZwlrLayerSurfaceV1.anchor.bottom | ZwlrLayerSurfaceV1.anchor.right),
}

ANCHOR_ANGLES = {
    CORNER_ANCHORS['top_left']: (0, math.pi / 2),
    CORNER_ANCHORS['top_right']: (math.pi / 2, math.pi),
    CORNER_ANCHORS['bottom_left']: (1.5 * math.pi, 2 * math.pi),
    CORNER_ANCHORS['bottom_right']: (math.pi, 1.5 * math.pi),
}

INPUT_LAYER = int(ZwlrLayerShellV1.layer.overlay)
WAVE_LAYER = int(ZwlrLayerShellV1.layer.top)


class TeeStream:
    def __init__(self, original_stream, file_handle):
        self.original_stream = original_stream
        self.file_handle = file_handle

    def write(self, data):
        self.original_stream.write(data)
        self.file_handle.write(data)

    def flush(self):
        self.original_stream.flush()
        self.file_handle.flush()

    def isatty(self):
        return getattr(self.original_stream, 'isatty', lambda: False)()


class NsdClient:
    """Minimal Unix Domain Socket client for relaying corner triggers to nsd."""

    def __init__(self, socket_path, timeout=0.25):
        self.socket_path = socket_path
        self.timeout = timeout

    def send_message(self, message):
        try:
            encoded = json.dumps(message).encode('utf-8') + b'\n'
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(self.timeout)
                client.connect(self.socket_path)
                client.sendall(encoded)
            return True
        except FileNotFoundError:
            print(f'[nsd] socket not found: {self.socket_path}')
        except Exception as exc:
            print(f'[nsd] send failed: {exc}')
        return False


def setup_log_tee(log_path):
    if not log_path:
        return None

    expanded = os.path.expanduser(os.path.expandvars(log_path))
    log_dir = os.path.dirname(expanded)
    if log_dir:
        os.makedirs(log_dir, exist_ok=True)

    handle = open(expanded, 'w', encoding='utf-8', buffering=1)
    sys.stdout = TeeStream(sys.stdout, handle)
    sys.stderr = TeeStream(sys.stderr, handle)
    print(f'Logging active: {expanded}')
    return handle


def _wayland_socket_candidates():
    runtime_dir = os.environ.get('XDG_RUNTIME_DIR', f'/run/user/{os.getuid()}')
    env_socket = os.environ.get('WAYLAND_DISPLAY')

    sockets = []
    if os.path.isdir(runtime_dir):
        for entry in os.listdir(runtime_dir):
            if entry.startswith('wayland-') and not entry.endswith('.lock'):
                sockets.append(entry)

    def socket_sort_key(name):
        match = re.match(r'^wayland-(\d+)$', name)
        if match:
            return int(match.group(1))
        return 9999

    sockets = sorted(set(sockets), key=socket_sort_key)

    candidates = []
    if env_socket:
        candidates.append(env_socket)
    for sock in sockets:
        if sock not in candidates:
            candidates.append(sock)

    return runtime_dir, candidates


def connect_wayland_display():
    runtime_dir, candidates = _wayland_socket_candidates()
    print(
        f"Wayland connect probe: XDG_RUNTIME_DIR={runtime_dir}, "
        f"WAYLAND_DISPLAY={os.environ.get('WAYLAND_DISPLAY', '<unset>')}, "
        f"candidates={candidates}"
    )

    last_error = None

    for socket_name in candidates:
        try:
            print(f'Trying Wayland socket: {socket_name}')
            display = Display(socket_name)
            display.connect()
            os.environ['WAYLAND_DISPLAY'] = socket_name
            print(f'Connected to Wayland display: {socket_name}')
            return display
        except Exception as exc:
            last_error = exc
            print(f'Failed socket {socket_name}: {exc}')

    try:
        print('Trying default Display() without explicit socket')
        display = Display()
        display.connect()
        print('Connected to Wayland display via default socket')
        return display
    except Exception as exc:
        last_error = exc

    raise ValueError(f'Unable to connect to any Wayland display (last error: {last_error})')


class ShmBuffer:
    def __init__(self, shm: WlShm, width: int, height: int):
        self.width = width
        self.height = height
        self.stride = width * 4
        self.size = self.stride * height

        self.temp_file = tempfile.TemporaryFile()
        self.temp_file.truncate(self.size)
        self.mmap_obj = mmap.mmap(self.temp_file.fileno(), self.size)

        self.pool = shm.create_pool(self.temp_file.fileno(), self.size)
        self.buffer = self.pool.create_buffer(0, width, height, self.stride, int(WlShm.format.argb8888))

    def destroy(self):
        try:
            self.buffer.destroy()
        except Exception:
            pass
        try:
            self.pool.destroy()
        except Exception:
            pass
        try:
            self.mmap_obj.close()
        except Exception:
            pass
        try:
            self.temp_file.close()
        except Exception:
            pass


class HotCornerArea:
    def __init__(self, name, corner, config_section, global_config, verbose=False):
        self.name = name
        self.corner = corner
        self.verbose = verbose
        self.anchor = CORNER_ANCHORS.get(corner, CORNER_ANCHORS['top_left'])
        self.command = config_section.get('command', '').strip()
        self.enabled = config_section.getboolean('enabled', False)
        self.size = max(1, config_section.getint('size', 2))
        min_hit_size = self._parse_positive_int(global_config.get('hit_size', '16'), 16)
        self.hit_size = max(self.size, min_hit_size)

        self.dwell_time = max(1, global_config.getint('dwell_time', 300))
        self.radius = max(8, global_config.getint('visual_radius', 80))
        self.color = self._parse_color(global_config.get('wave_color', '0.3, 0.6, 1.0, 0.8'))
        self.warning_color = self._parse_color(global_config.get('warning_color', '1.0, 0.1, 0.1, 0.9'))
        self.warning_threshold = self._parse_threshold(global_config.get('warning_threshold', '0.85'))

        self.hovered = False
        self.command_fired = False
        self.start_time = 0.0
        self.needs_redraw = True

        self.wave_surface = None
        self.wave_layer_surface = None
        self.wave_buffer = None
        self.wave_ready = False

        self.start_angle = 0.0
        self.end_angle = 2.0 * math.pi
        self.center_x = 0.0
        self.center_y = 0.0

    def _parse_color(self, value):
        parts = [p.strip() for p in value.split(',')]
        if len(parts) != 4:
            return [0.3, 0.6, 1.0, 0.8]
        try:
            parsed = [float(p) for p in parts]
        except ValueError:
            return [0.3, 0.6, 1.0, 0.8]
        return [min(1.0, max(0.0, v)) for v in parsed]

    def _parse_threshold(self, value):
        try:
            threshold = float(value)
        except ValueError:
            return 0.85
        return min(1.0, max(0.0, threshold))

    def _parse_positive_int(self, value, fallback):
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            return fallback
        return max(1, parsed)

    def configure_wave_geometry(self):
        self.start_angle, self.end_angle = ANCHOR_ANGLES.get(self.anchor, (0, 2 * math.pi))
        self.center_x = self.radius if (self.anchor & int(ZwlrLayerSurfaceV1.anchor.right)) else 0
        self.center_y = self.radius if (self.anchor & int(ZwlrLayerSurfaceV1.anchor.bottom)) else 0

    def on_pointer_enter(self):
        if not self.enabled:
            return
        if self.verbose:
            print(f'[{self.name}] pointer enter')
        self.hovered = True
        self.command_fired = False
        self.start_time = time.time()
        self.needs_redraw = True

    def on_pointer_leave(self):
        if self.hovered and self.verbose:
            print(f'[{self.name}] pointer leave')
        self.hovered = False
        self.command_fired = False
        self.needs_redraw = True

    def update(self, now_s: float):
        if not self.hovered:
            return None

        elapsed_ms = (now_s - self.start_time) * 1000.0
        if elapsed_ms >= self.dwell_time and not self.command_fired:
            self.command_fired = True
            self.hovered = False
            self.needs_redraw = True
            return {
                'corner': self.corner,
                'name': self.name,
                'command': self.command,
                'dwell_time': self.dwell_time,
                'triggered_at': now_s,
            }

        return None


class HCornersApp:
    def __init__(self, config_path, cli_verbose=False):
        self.config_path = config_path
        print(f'Starting h-corners with config: {self.config_path}')
        self.config = self._load_config(config_path)

        self.display = connect_wayland_display()
        self.registry = self.display.get_registry()

        self.compositor = None
        self.layer_shell = None
        self.seat = None
        self.pointer = None
        self.shm = None

        self.outputs = {}
        self.screen_width = 0
        self.screen_height = 0

        self.input_surface = None
        self.input_layer_surface = None
        self.input_buffer = None
        self.input_ready = False

        self.layer_surface_to_area = {}
        self.current_hover_area = None

        daemon_cfg = self.config['Daemon'] if self.config.has_section('Daemon') else {}
        self.nsd_enabled = self._parse_bool(daemon_cfg.get('enabled', 'false'))
        self.nsd_socket_path = daemon_cfg.get('socket_path', DEFAULT_NSD_SOCKET_PATH).strip() or DEFAULT_NSD_SOCKET_PATH
        self.nsd_relay_action = daemon_cfg.get('relay_action', 'hotcorner.trigger').strip() or 'hotcorner.trigger'
        self.nsd_fallback_to_local = self._parse_bool(daemon_cfg.get('fallback_to_local_command', 'true'))
        self.nsd_client = NsdClient(self.nsd_socket_path) if self.nsd_enabled else None

        self.registry.dispatcher['global'] = self._registry_global

        global_cfg = self.config['Global'] if self.config.has_section('Global') else self.config.defaults()
        config_verbose = self._parse_bool(global_cfg.get('verbose', 'false'))
        self.verbose = bool(cli_verbose or config_verbose)
        print(f'Logging verbosity: {"verbose" if self.verbose else "normal"}')
        if self.nsd_enabled:
            print(
                f"nsd relay enabled: socket={self.nsd_socket_path} "
                f"action={self.nsd_relay_action} fallback_local={self.nsd_fallback_to_local}"
            )
        self.corner_areas = []
        self.corner_by_name = {}
        corners = [
            ('TopLeft', 'top_left'),
            ('TopRight', 'top_right'),
            ('BottomLeft', 'bottom_left'),
            ('BottomRight', 'bottom_right'),
        ]
        for section_name, corner_name in corners:
            section = self.config[section_name] if self.config.has_section(section_name) else {}
            area = HotCornerArea(section_name, corner_name, section, global_cfg, verbose=self.verbose)
            self.corner_areas.append(area)
            self.corner_by_name[corner_name] = area

        self.display.roundtrip()
        self.display.roundtrip()

        if self.compositor is None or self.layer_shell is None or self.shm is None:
            raise RuntimeError('Required Wayland globals missing (wl_compositor/zwlr_layer_shell_v1/wl_shm)')

        if self.screen_width <= 0 or self.screen_height <= 0:
            self.screen_width = 1920
            self.screen_height = 1080
            print('No wl_output mode received, fallback geometry 1920x1080')

        print(f'Monitor geometry: {self.screen_width}x{self.screen_height}')

        for area in self.corner_areas:
            if area.enabled:
                print(f'[{area.name}] enabled size={area.size} dwell={area.dwell_time} command={area.command!r}')
            else:
                print(f'[{area.name}] disabled')
            area.configure_wave_geometry()

        self._create_input_surface()
        self._create_wave_surfaces()
        self._render_all_waves(force=True)

    def _parse_bool(self, value):
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in {'1', 'true', 'yes', 'on'}

    def _vlog(self, message):
        if self.verbose:
            print(message)

    def _load_config(self, path):
        parser = configparser.ConfigParser()
        if not parser.read(path):
            raise FileNotFoundError(f'Config not found or unreadable: {path}')
        print(f'Config loaded: {path}')
        return parser

    def _registry_global(self, registry: WlRegistry, global_id, interface, version):
        if interface == 'wl_compositor':
            self.compositor = registry.bind(global_id, WlCompositor, min(version, 4))
            print('Bound: wl_compositor')
        elif interface == 'zwlr_layer_shell_v1':
            self.layer_shell = registry.bind(global_id, ZwlrLayerShellV1, min(version, 4))
            print('Bound: zwlr_layer_shell_v1')
        elif interface == 'wl_seat':
            self.seat = registry.bind(global_id, WlSeat, min(version, 5))
            self.seat.dispatcher['capabilities'] = self._on_seat_capabilities
            print('Bound: wl_seat')
        elif interface == 'wl_output':
            output = registry.bind(global_id, WlOutput, min(version, 3))
            output.dispatcher['mode'] = self._on_output_mode
            self.outputs[global_id] = output
            print(f'Bound: wl_output id={global_id}')
        elif interface == 'wl_shm':
            self.shm = registry.bind(global_id, WlShm, min(version, 1))
            print('Bound: wl_shm')

    def _on_seat_capabilities(self, _seat, capabilities):
        pointer_flag = int(WlSeat.capability.pointer)
        if capabilities & pointer_flag and self.pointer is None:
            self.pointer = self.seat.get_pointer()
            self.pointer.dispatcher['enter'] = self._on_pointer_enter
            self.pointer.dispatcher['leave'] = self._on_pointer_leave
            self.pointer.dispatcher['motion'] = self._on_pointer_motion
            print('Pointer listener ready')

    def _on_output_mode(self, _output, flags, width, height, _refresh):
        current_flag = int(WlOutput.mode.current)
        if flags & current_flag:
            self.screen_width = int(width)
            self.screen_height = int(height)
            print(f'Wayland output mode current: {self.screen_width}x{self.screen_height}')

    def _create_input_surface(self):
        self.input_surface = self.compositor.create_surface()
        self.input_layer_surface = self.layer_shell.get_layer_surface(
            self.input_surface,
            None,
            INPUT_LAYER,
            'h-corners-input',
        )

        all_edges = int(
            ZwlrLayerSurfaceV1.anchor.top
            | ZwlrLayerSurfaceV1.anchor.bottom
            | ZwlrLayerSurfaceV1.anchor.left
            | ZwlrLayerSurfaceV1.anchor.right
        )
        self.input_layer_surface.set_anchor(all_edges)
        self.input_layer_surface.set_size(self.screen_width, self.screen_height)
        self.input_layer_surface.set_exclusive_zone(0)
        self.input_layer_surface.set_keyboard_interactivity(int(ZwlrLayerSurfaceV1.keyboard_interactivity.none))
        self.input_layer_surface.dispatcher['configure'] = self._on_input_configure
        self.input_layer_surface.dispatcher['closed'] = self._on_input_closed
        self.input_surface.commit()

        print(
            f'[Input] surface created layer=overlay size={self.screen_width}x{self.screen_height} '
            f'with corner input regions'
        )

    def _create_wave_surfaces(self):
        for area in self.corner_areas:
            if not area.enabled:
                continue

            area.wave_surface = self.compositor.create_surface()
            area.wave_layer_surface = self.layer_shell.get_layer_surface(
                area.wave_surface,
                None,
                WAVE_LAYER,
                f'h-corners-wave-{area.name.lower()}',
            )
            area.wave_layer_surface.set_anchor(area.anchor)
            area.wave_layer_surface.set_size(area.radius, area.radius)
            area.wave_layer_surface.set_exclusive_zone(0)
            area.wave_layer_surface.set_keyboard_interactivity(int(ZwlrLayerSurfaceV1.keyboard_interactivity.none))
            area.wave_layer_surface.dispatcher['configure'] = self._on_wave_configure
            area.wave_layer_surface.dispatcher['closed'] = self._on_layer_surface_closed

            wave_input_region = self.compositor.create_region()
            area.wave_surface.set_input_region(wave_input_region)
            wave_input_region.destroy()

            area.wave_surface.commit()
            self.layer_surface_to_area[area.wave_layer_surface] = area

            print(f'[{area.name}] wave-surface created (layer=top, radius={area.radius})')

        self.display.roundtrip()

    def _apply_corner_input_regions(self):
        region = self.compositor.create_region()

        for area in self.corner_areas:
            if not area.enabled:
                continue
            size = area.hit_size
            if area.corner == 'top_left':
                region.add(0, 0, size, size)
                self._vlog(f'[{area.name}] hit-region: x=0..{size-1}, y=0..{size-1}')
            elif area.corner == 'top_right':
                region.add(self.screen_width - size, 0, size, size)
                self._vlog(f'[{area.name}] hit-region: x={self.screen_width - size}..{self.screen_width - 1}, y=0..{size-1}')
            elif area.corner == 'bottom_left':
                region.add(0, self.screen_height - size, size, size)
                self._vlog(f'[{area.name}] hit-region: x=0..{size-1}, y={self.screen_height - size}..{self.screen_height - 1}')
            elif area.corner == 'bottom_right':
                region.add(self.screen_width - size, self.screen_height - size, size, size)
                self._vlog(
                    f'[{area.name}] hit-region: '
                    f'x={self.screen_width - size}..{self.screen_width - 1}, '
                    f'y={self.screen_height - size}..{self.screen_height - 1}'
                )

        self.input_surface.set_input_region(region)
        region.destroy()

    def _on_input_configure(self, _layer_surface, serial, width, height):
        self.input_layer_surface.ack_configure(serial)

        buffer_w = max(1, width if width > 0 else self.screen_width)
        buffer_h = max(1, height if height > 0 else self.screen_height)

        if self.input_buffer is None or self.input_buffer.width != buffer_w or self.input_buffer.height != buffer_h:
            if self.input_buffer is not None:
                self.input_buffer.destroy()
            self.input_buffer = ShmBuffer(self.shm, buffer_w, buffer_h)

        self._paint_transparent(self.input_buffer)
        self._apply_corner_input_regions()

        self.input_surface.attach(self.input_buffer.buffer, 0, 0)
        self.input_surface.damage(0, 0, self.input_buffer.width, self.input_buffer.height)
        self.input_surface.commit()
        self.input_ready = True

        self._vlog(f'[Input] configured serial={serial} size={self.input_buffer.width}x{self.input_buffer.height}')

    def _on_input_closed(self, _layer_surface):
        print('[Input] layer-surface closed by compositor')

    def _on_wave_configure(self, layer_surface, serial, width, height):
        area = self.layer_surface_to_area.get(layer_surface)
        if area is None:
            return

        layer_surface.ack_configure(serial)

        buffer_w = max(1, width if width > 0 else area.radius)
        buffer_h = max(1, height if height > 0 else area.radius)

        if area.wave_buffer is None or area.wave_buffer.width != buffer_w or area.wave_buffer.height != buffer_h:
            if area.wave_buffer is not None:
                area.wave_buffer.destroy()
            area.wave_buffer = ShmBuffer(self.shm, buffer_w, buffer_h)

        self._paint_transparent(area.wave_buffer)
        area.wave_surface.attach(area.wave_buffer.buffer, 0, 0)
        area.wave_surface.damage(0, 0, area.wave_buffer.width, area.wave_buffer.height)
        area.wave_surface.commit()
        area.wave_ready = True
        self._vlog(f'[{area.name}] wave configured serial={serial} size={area.wave_buffer.width}x{area.wave_buffer.height}')

    def _on_layer_surface_closed(self, layer_surface):
        area = self.layer_surface_to_area.get(layer_surface)
        if area is not None:
            print(f'[{area.name}] wave layer-surface closed by compositor')

    def _paint_transparent(self, shm_buffer: ShmBuffer):
        surface = cairo.ImageSurface.create_for_data(
            shm_buffer.mmap_obj,
            cairo.FORMAT_ARGB32,
            shm_buffer.width,
            shm_buffer.height,
            shm_buffer.stride,
        )
        cr = cairo.Context(surface)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.paint()
        surface.flush()

    def _detect_corner(self, surface_x: float, surface_y: float):
        x = int(surface_x)
        y = int(surface_y)

        candidates = [
            self.corner_by_name['top_left'],
            self.corner_by_name['top_right'],
            self.corner_by_name['bottom_left'],
            self.corner_by_name['bottom_right'],
        ]

        for area in candidates:
            if not area.enabled:
                continue
            size = area.hit_size
            if area.corner == 'top_left' and x < size and y < size:
                return area
            if area.corner == 'top_right' and x >= self.screen_width - size and y < size:
                return area
            if area.corner == 'bottom_left' and x < size and y >= self.screen_height - size:
                return area
            if area.corner == 'bottom_right' and x >= self.screen_width - size and y >= self.screen_height - size:
                return area

        return None

    def _set_hover_area(self, new_area):
        if new_area is self.current_hover_area:
            return

        if self.current_hover_area is not None:
            self.current_hover_area.on_pointer_leave()

        self.current_hover_area = new_area

        if self.current_hover_area is not None:
            self.current_hover_area.on_pointer_enter()

    def _on_pointer_enter(self, _pointer: WlPointer, _serial, surface, sx, sy):
        self._vlog(f'[pointer] enter event surface id={id(surface)} pos=({sx:.2f},{sy:.2f})')
        if surface != self.input_surface:
            self._vlog('[pointer] enter ignored: not input surface')
            return
        detected = self._detect_corner(sx, sy)
        self._set_hover_area(detected)

    def _on_pointer_motion(self, _pointer: WlPointer, _time, sx, sy):
        if self.current_hover_area is None:
            self._vlog(f'[pointer] motion pos=({sx:.2f},{sy:.2f})')
        detected = self._detect_corner(sx, sy)
        self._set_hover_area(detected)

    def _on_pointer_leave(self, _pointer: WlPointer, _serial, surface):
        self._vlog(f'[pointer] leave event surface id={id(surface)}')
        if surface != self.input_surface:
            self._vlog('[pointer] leave ignored: not input surface')
            return
        self._set_hover_area(None)

    def _render_wave(self, area: HotCornerArea, now_s: float):
        if not area.wave_ready or area.wave_buffer is None or area.wave_surface is None:
            return

        elapsed_ms = (now_s - area.start_time) * 1000.0 if area.hovered else 0.0
        progress = min(elapsed_ms / area.dwell_time, 1.0) if area.hovered else 0.0

        warning_threshold_ms = area.dwell_time * area.warning_threshold
        wave_warning = area.hovered and elapsed_ms >= warning_threshold_ms
        if wave_warning:
            base_r, base_g, base_b = area.warning_color[0], area.warning_color[1], area.warning_color[2]
        else:
            base_r, base_g, base_b = area.color[0], area.color[1], area.color[2]

        shm_buffer = area.wave_buffer
        surface = cairo.ImageSurface.create_for_data(
            shm_buffer.mmap_obj,
            cairo.FORMAT_ARGB32,
            shm_buffer.width,
            shm_buffer.height,
            shm_buffer.stride,
        )
        cr = cairo.Context(surface)

        cr.set_source_rgba(0, 0, 0, 0)
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)

        if area.hovered:
            for ring_index in range(3):
                ring_progress = progress - ring_index * 0.2
                if ring_progress <= 0:
                    continue
                alpha = area.color[3] * (1.0 - min(ring_progress, 1.0))
                radius = min(1.0, ring_progress) * area.radius
                cr.set_source_rgba(base_r, base_g, base_b, alpha)
                cr.set_line_width(2)
                cr.arc(area.center_x, area.center_y, radius, area.start_angle, area.end_angle)
                cr.stroke()

        surface.flush()

        area.wave_surface.attach(shm_buffer.buffer, 0, 0)
        area.wave_surface.damage(0, 0, shm_buffer.width, shm_buffer.height)
        area.wave_surface.commit()
        area.needs_redraw = False

    def _render_all_waves(self, force=False):
        now_s = time.time()
        for area in self.corner_areas:
            if not area.enabled:
                continue
            trigger_payload = area.update(now_s)
            if trigger_payload is not None:
                self._handle_corner_trigger(area, trigger_payload)
            if force or area.hovered or area.needs_redraw:
                self._render_wave(area, now_s)

    def _relay_corner_trigger(self, area: HotCornerArea, payload):
        if not self.nsd_client:
            return False

        message = {
            'src': 'h-corners',
            'type': 'command',
            'action': self.nsd_relay_action,
            'payload': payload,
        }
        if self.nsd_client.send_message(message):
            print(f'[{area.name}] relayed to nsd -> {self.nsd_relay_action}')
            return True
        return False

    def _execute_local_command(self, area: HotCornerArea):
        if area.command:
            print(f'[{area.name}] trigger -> {area.command}')
            try:
                subprocess.Popen(area.command, shell=True)
            except Exception as exc:
                print(f'[{area.name}] command failed: {exc}')
        else:
            print(f'[{area.name}] trigger without command')

    def _handle_corner_trigger(self, area: HotCornerArea, payload):
        relayed = self._relay_corner_trigger(area, payload)
        if not self.nsd_enabled:
            self._execute_local_command(area)
            return
        if not relayed and self.nsd_fallback_to_local:
            print(f'[{area.name}] nsd relay unavailable, using local fallback')
            self._execute_local_command(area)
        elif not relayed:
            print(f'[{area.name}] nsd relay failed and local fallback is disabled')

    def run(self):
        def dispatch_loop():
            while True:
                self.display.dispatch(block=True)

        thread = threading.Thread(target=dispatch_loop, daemon=True)
        thread.start()

        while True:
            self._render_all_waves()
            self.display.flush()
            time.sleep(0.016)


def resolve_config_path(cli_path):
    if cli_path:
        expanded = os.path.abspath(os.path.expanduser(cli_path))
        if os.path.exists(expanded):
            return expanded
        if expanded != DEFAULT_CONFIG_PATH and os.path.exists(DEFAULT_CONFIG_PATH):
            print(
                f"Config '{expanded}' not found, falling back to '{DEFAULT_CONFIG_PATH}'.",
                file=sys.stderr,
            )
            return DEFAULT_CONFIG_PATH
        raise FileNotFoundError(f"Config '{expanded}' not found.")

    if os.path.exists(DEFAULT_CONFIG_PATH):
        return DEFAULT_CONFIG_PATH
    raise FileNotFoundError(f"Default config not found: '{DEFAULT_CONFIG_PATH}'.")


def parse_args():
    parser = argparse.ArgumentParser(description='Hot corners for Wayland/Labwc')
    parser.add_argument(
        '-c',
        '--config',
        default=None,
        help='Path to config file (default: ./hcorners.conf)',
    )
    parser.add_argument(
        '-l',
        '--log',
        default=DEFAULT_LOG_PATH,
        help=f'Path to log file (default: {DEFAULT_LOG_PATH})',
    )
    parser.add_argument(
        '--verbose',
        action='store_true',
        help='Enable detailed runtime logs (overrides [Global].verbose).',
    )
    return parser.parse_args()


def main():
    args = parse_args()
    log_handle = setup_log_tee(args.log)
    if log_handle is not None:
        atexit.register(log_handle.close)

    try:
        config_path = resolve_config_path(args.config)
        app = HCornersApp(config_path, cli_verbose=args.verbose)
        app.run()
    except Exception as exc:
        print(f'Fatal error: {exc}')
        traceback.print_exc()
        raise


if __name__ == '__main__':
    main()
