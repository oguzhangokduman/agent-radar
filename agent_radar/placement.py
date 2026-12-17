"""Native Radar geometry, drag tracking, and animation."""
import logging
import threading
import time

from . import position as pos, winutil as win

log = logging.getLogger('agent_radar')
FRAME_SECONDS = 1 / 60


class Placement:
    def init_placement(self):
        self.displays = []
        self.monitor = None
        self.bars = {}
        self.bounds = None
        self.anchor = [0., 0.]
        self.anchor_goal = (0., 0.)
        self.anchor_v = [0., 0.]
        self.drag_origin = None
        self.dragged = False
        self.reduced_motion = False
        self.base = (20, 20)
        self.shape = [20., 20., 7.]
        self.goal = tuple(self.shape)
        self.expand = self.goal[:2]
        self.shape_start = self.goal
        self.shape_started = 0.
        self.shape_state = 'icon'
        self.shape_speed = 1.
        self.frame = self.region = None
        self.motion = threading.Event()
        self.native_ready = threading.Event()

    def mode(self):
        mode = self.cfg.get('position_mode')
        return mode if mode in pos.MODES else 'manual'

    def can_drag(self):
        return self.mode() == 'manual' and not self.cfg.get('position_locked')

    def limits(self):
        m = self.monitor
        l, t, r, b = self.bounds if self.mode() == 'safe' else m.rect
        return max(1, min(400, int((r-l)/m.scale))), max(1, min(640, int((b-t)/m.scale)))

    @staticmethod
    def valid_point(point):
        return (isinstance(point, (list, tuple)) and len(point) == 2
                and all(type(v) in (int, float) and abs(v) < 1_000_000 for v in point))

    def save_anchor(self, m, point):
        self.cfg.save_position(m.id, tuple(round((v-o)/m.scale, 2) for v, o in zip(point, m.rect)))

    def refresh_displays(self):
        displays = win.monitors()
        if not displays:
            raise RuntimeError('No active Windows monitor')
        changed = self.displays != displays
        self.displays = displays
        self.bars = win.taskbar_layout(displays)
        selected = self.cfg.get('monitor')
        legacy = self.cfg.get('anchor')
        if self.monitor is None and not selected and self.valid_point(legacy):
            m = pos.monitor_at(displays, legacy)
            self.save_anchor(m, legacy)
            selected = m.id
        old = self.monitor
        self.monitor = pos.select_monitor(displays, selected)
        self.update_anchor(snap=old is None or old.id != self.monitor.id)
        return changed

    def update_anchor(self, snap=False):
        m, mode = self.monitor, self.mode()
        bounds, edge = m.work, None
        bar = self.bars.get(m.id)
        if mode != 'manual' and bar:
            hwnd, edge, full, auto_hide = bar
            if mode == 'safe':
                bounds = pos.intersection(m.work, pos.taskbar_bounds(m.rect, edge, full, full=True))
            else:
                live = win.window_rect(hwnd)
                if live:
                    dynamic = pos.taskbar_bounds(m.rect, edge, live)
                    if auto_hide:
                        i = pos.EDGES.index(edge)
                        bounds = tuple(dynamic[j] if i == j else m.work[j] for j in range(4))
                    else:
                        bounds = pos.intersection(m.work, dynamic)
        self.bounds = bounds
        l, t, r, b = bounds
        s = m.scale
        x = l + (12 + self.base[0])*s if edge == 'left' else r - 12*s
        y = t + (10 + self.base[1])*s if edge == 'top' else b - 10*s
        positions = self.cfg.get('positions')
        point = positions.get(m.id) if isinstance(positions, dict) else None
        if mode == 'manual' and self.valid_point(point):
            x, y = m.rect[0]+point[0]*s, m.rect[1]+point[1]*s
        self.anchor_goal = (x, y)
        if snap or mode != 'follow' or self.hidden or self.reduced_motion:
            self.anchor[:] = self.anchor_goal
            self.anchor_v[:] = [0., 0.]

    def apply_frame(self):
        if not self.hwnd or self.hidden:
            return
        m = self.monitor
        s = m.scale
        bounds = self.bounds if self.mode() == 'safe' else m.rect
        mini = pos.mini_rect(self.anchor, tuple(round(v*s) for v in self.base), bounds)
        size = tuple(max(1, round(v*s)) for v in self.shape[:2])
        l, t, r, b = map(round, pos.expanded_rect(mini, size, bounds, tuple(v*s for v in self.expand)))
        region = (r-l, b-t, round(self.shape[2]*s*2))
        frame = (l, t, r-l, b-t)
        resize = frame != self.frame or win.window_rect(self.hwnd) != (l, t, r, b)
        clip = region != self.region
        if not (resize or clip):
            return

        # Apply both changes in one dispatch on the HWND's owning thread.
        # No JS call or viewport/layout round trip is needed to schedule a frame.
        def commit():
            if clip:
                win.round_region(self.hwnd, *region[:2], region[2]/2)
            if resize:
                # WM_DPICHANGED may resize the WinForms window after a monitor hop.
                win.place(self.hwnd, *frame, show=False)

        from System import Action
        self.window.native.Invoke(Action(commit))
        self.region, self.frame = region, frame

    def animate(self):
        last = time.monotonic()
        next_bar, next_displays = 0., last + 3
        moving = False
        deadline = last
        while not self.stop.is_set():
            if moving:
                # Absolute deadline, not "16 ms plus window resize/repaint".
                # On Windows, Python 3.11+ sleep uses a high-resolution timer.
                delay = deadline - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
            else:
                self.motion.wait(.15)
                deadline = time.monotonic()
            self.motion.clear()
            if self.stop.is_set():
                break
            try:
                now = time.monotonic()
                with self.lock:
                    dt, last = min(.033, now-last), now
                    changed = False
                    if now >= next_displays and not moving and not self.drag_origin:
                        changed = self.refresh_displays()
                        next_displays = now + 3
                        next_bar = now + .15
                    if self.mode() == 'follow' and now >= next_bar:
                        self.update_anchor()
                        next_bar = now + .15
                    if self.drag_origin:
                        self.drag_move()
                    if tuple(self.shape) != self.goal:
                        elapsed = (now - self.shape_started) * self.shape_speed
                        self.shape[:] = pos.morph_shape(self.shape_start, self.goal, elapsed)
                    for i, goal in enumerate(self.anchor_goal):
                        if self.anchor[i] != goal or self.anchor_v[i]:
                            self.anchor[i], self.anchor_v[i] = pos.spring_step(self.anchor[i], goal, self.anchor_v[i], dt)
                    self.apply_frame()
                    moving = not self.hidden and (self.drag_origin is not None or tuple(self.shape) != self.goal
                                                  or tuple(self.anchor) != self.anchor_goal or any(self.anchor_v))
                deadline = max(deadline + FRAME_SECONDS, now)
                if changed:
                    self.push_config()
                    self.refresh_tray(menu=True)
            except Exception:
                moving = False
                log.exception('konum izleme')

    def set_shape(self, state, w, h, radius, reduced=False):
        with self.lock:
            self.reduced_motion = bool(reduced)
            new = (pos.clamp(float(w), 1, 400), pos.clamp(float(h), 1, 640),
                   pos.clamp(float(radius), 1, 36))
            if state == 'mini':
                self.base = new[:2]
            if state in ('mini', 'icon'):
                self.expand = tuple(max(a, b) for a, b in zip(self.goal[:2], self.shape[:2]))
            else:
                self.expand = new[:2]
            if new != self.goal:
                greeting = state == 'hello' or (self.shape_state == 'hello' and state == 'mini')
                self.shape_speed = .5 if greeting else 1.
                self.shape_start = tuple(self.shape)
                self.shape_started = time.monotonic()
                self.goal = new
            self.shape_state = state
            if self.reduced_motion:
                self.shape[:] = new
            if not self.drag_origin:
                self.update_anchor()
            self.motion.set()

    def wake(self):
        if not self.native_ready.wait(10):
            return
        with self.lock:
            if not self.hidden:
                return
            self.hidden = False
            self.shape[:] = self.goal = (20., 20., 7.)
            self.shape_start = self.goal
            self.expand = (20, 20)
            self.update_anchor(snap=True)
            self.apply_frame()
            # A native SW_SHOW does not update WinForms Visible or un-suspend WebView2.
            from System import Action
            form = self.window.native
            form.Invoke(Action(form.Show))

    def rest(self):
        with self.lock:
            self.hidden = True
            self.frame = None
            if self.hwnd:
                self.window.hide()

    def drag_begin(self):
        with self.lock:
            if not self.can_drag():
                return False
            m = self.monitor
            cursor = win.cursor_pos()
            mini = pos.mini_rect(self.anchor, tuple(round(v*m.scale) for v in self.base), m.rect)
            self.drag_origin = (cursor, tuple((v-c)/m.scale for v, c in zip(mini[2:], cursor)))
            self.dragged = False
            self.motion.set()
            return True

    def drag_move(self):
        origin, offset = self.drag_origin
        cursor = win.cursor_pos()
        if not self.dragged and sum((a-b)**2 for a, b in zip(cursor, origin)) < (5*self.monitor.scale)**2:
            return
        self.dragged = True
        self.monitor = m = pos.monitor_at(self.displays, cursor)
        candidate = [p + v*m.scale for p, v in zip(cursor, offset)]
        mini = pos.mini_rect(candidate, tuple(round(v*m.scale) for v in self.base), m.rect)
        self.anchor_goal = mini[2:]
        self.anchor[:] = self.anchor_goal

    def drag_end(self):
        with self.lock:
            if not self.drag_origin:
                return False
            self.drag_move()
            changed = self.dragged
            self.drag_origin = None
            if changed:
                self.save_anchor(self.monitor, self.anchor)
            self.update_anchor(snap=True)
            self.motion.set()
        if changed:
            self.push_config()
            self.refresh_tray(menu=True)
        return changed
