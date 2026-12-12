"""Pure physical-pixel placement math; no Windows calls."""
from dataclasses import dataclass

Rect = tuple[int, int, int, int]
MODES = ('manual', 'safe', 'follow')
EDGES = ('left', 'top', 'right', 'bottom')


@dataclass(frozen=True)
class Monitor:
    id: str
    rect: Rect
    work: Rect
    primary: bool
    scale: float = 1.0
    handle: int = 0


def clamp(value, lo, hi):
    return max(lo, min(value, hi))


def select_monitor(monitors, monitor_id):
    return next((m for m in monitors if m.id == monitor_id),
                next((m for m in monitors if m.primary), monitors[0]))


def monitor_at(monitors, point):
    x, y = point
    def distance(m):
        l, t, r, b = m.rect
        return (x - clamp(x, l, r-1))**2 + (y - clamp(y, t, b-1))**2
    return min(monitors, key=distance)


def taskbar_bounds(rect, edge, bar, full=False):
    l, t, r, b = rect
    bl, bt, br, bb = bar
    vertical = edge in ('left', 'right')
    thickness = (br-bl) if vertical else (bb-bt)
    limit = (r-l) if vertical else (b-t)
    if not 0 < thickness < limit / 2:
        return rect
    if edge == 'left':
        depth = thickness if full else clamp(br-l, 0, thickness)
        return (l+depth, t, r, b) if depth > 3 else rect
    if edge == 'top':
        depth = thickness if full else clamp(bb-t, 0, thickness)
        return (l, t+depth, r, b) if depth > 3 else rect
    if edge == 'right':
        depth = thickness if full else clamp(r-bl, 0, thickness)
        return (l, t, r-depth, b) if depth > 3 else rect
    depth = thickness if full else clamp(b-bt, 0, thickness)
    return (l, t, r, b-depth) if depth > 3 else rect


def intersection(a, b):
    return max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])


def mini_rect(anchor, size, bounds):
    l, t, r, b = bounds
    w, h = min(size[0], r-l), min(size[1], b-t)
    x = clamp(anchor[0], l+w, r)
    y = clamp(anchor[1], t+h, b)
    return x-w, y-h, x, y


def expanded_rect(mini, size, bounds, target_size=None):
    l, t, r, b = bounds
    ml, mt, mr, mb = mini
    w, h = min(size[0], r-l), min(size[1], b-t)
    tw, th = target_size or size
    # Prefer left/up, flip if the other direction gives more room. Use target
    # size to keep the direction stable throughout the spring.
    x = ml if mr-l < tw and r-ml > mr-l else mr-w
    y = mt if mb-t < th and b-mt > mb-t else mb-h
    x, y = clamp(x, l, r-w), clamp(y, t, b-h)
    return x, y, x+w, y+h


MORPH_SECONDS = .30


def morph_shape(start, goal, elapsed):
    """Time-based, monotonic easing from the last painted shape to its target."""
    u = clamp(elapsed / MORPH_SECONDS, 0., 1.)
    if u >= 1:
        return goal
    # Fast takeoff with a soft landing: zero speed and acceleration at rest.
    eased = 1 - (1-u)**4 * (1 + 4*u)
    return tuple(a + (b-a)*eased for a, b in zip(start, goal))


def spring_step(value, goal, velocity, dt):
    """Damped spring, integrated in small steps even after a slow frame."""
    for _ in range(4):
        step = dt / 4
        velocity += (280 * (goal-value) - 25 * velocity) * step
        value += velocity * step
    if abs(goal-value) < .12 and abs(velocity) < 1:
        return goal, 0
    return value, velocity
