import lvgl as lv
import json

NAME = "Key Bindings"

try:
    _HERE = __file__.rsplit("/", 1)[0]
except Exception:
    _HERE = ""

# The app folder name on the device may differ from NAME, so try several
BINDINGS_PATHS = [p for p in (
    f"{_HERE}/resources/bindings.json" if _HERE else None,
    "/apps/key_bindings/resources/bindings.json",
    f"/apps/{NAME}/resources/bindings.json",
    "apps/key_bindings/resources/bindings.json",
    f"apps/{NAME}/resources/bindings.json",
) if p]

# Fallback if resources/bindings.json is missing or invalid
DEFAULT_DATA = {"apps": [
    {"name": "tmux", "leaderKey": "Ctrl+b", "bindings": [
        {"key": "c", "description": "New window"},
        {"key": "%", "description": "Split left/right"},
        {"key": "\"", "description": "Split top/bottom"},
        {"key": "d", "description": "Detach"}]},
]}

app_mgr = None
scr = None
data = None
path = []  # child indices from the root down to the node being shown
selected = 0  # highlighted row on a menu screen
view = "menu"  # "menu" (apps / categories) or "detail" (bindings)
detail_top = 0  # first visible item on the detail screen
remembered = {}  # tuple(path) -> last highlighted row, restored on re-entry
edit_timer = None  # keeps the encoder in editing mode while the app is open

CLOCKWISE_KEYS = tuple(
    k for k in (
        lv.KEY.LEFT,
        getattr(lv.KEY, "DOWN", None),
        getattr(lv.KEY, "NEXT", None),
    ) if k is not None
)
COUNTER_CLOCKWISE_KEYS = tuple(
    k for k in (
        lv.KEY.RIGHT,
        getattr(lv.KEY, "UP", None),
        getattr(lv.KEY, "PREV", None),
    ) if k is not None
)

# Cycled for apps that don't set "color" in bindings.json
PALETTE = [0x1F6FEB, 0x2EA043, 0xD29922, 0xA371F7, 0xDB6D28, 0x1B9AAA, 0xDB61A2]


def app_color(i):
    c = data["apps"][i].get("color")
    if c:
        try:
            return int(str(c).lstrip("#"), 16)
        except Exception:
            print("bad color:", c)
    return PALETTE[i % len(PALETTE)]


def children(node):
    # A node is a menu if it has "categories" (or "apps" for the root)
    return node.get("categories") or node.get("apps")


def node_at(p):
    node = data
    for i in p:
        node = children(node)[i]
    return node


def path_color():
    # Deepest explicit color on the path, else the app's palette color
    if not path:
        return 0x1F6FEB
    color = app_color(path[0])
    node = data
    for i in path:
        node = children(node)[i]
        c = node.get("color")
        if c:
            try:
                color = int(str(c).lstrip("#"), 16)
            except Exception:
                pass
    return color


def path_title():
    if not path:
        return data.get("title", "Key Bindings")
    names = []
    node = data
    for i in path:
        node = children(node)[i]
        names.append(node.get("name", "?"))
    return " > ".join(names[-2:])


def load_data():
    for path in BINDINGS_PATHS:
        try:
            with open(path) as f:
                d = json.load(f)
            print("bindings loaded:", path, len(d.get("apps", [])))
            return d
        except Exception as e:
            print("bindings load failed:", path, e)
    return DEFAULT_DATA


def get_resolution():
    try:
        import peripherals
        return peripherals.screen.screen_resolution
    except Exception:
        return (320, 240)


def focus_screen():
    if scr is None:
        return
    group = lv.group_get_default()
    if not group:
        return
    if group.get_focused() != scr:
        lv.group_focus_obj(scr)
    # LVGL encoder input only emits LV_KEY_LEFT / LV_KEY_RIGHT when the group is
    # in editing mode; lv_group_focus_obj resets editing to False.
    if not group.get_editing():
        group.set_editing(True)


def keep_editing(_t=None):
    # The system can reset the group's editing mode after on_start/on_resume
    # returns, which makes the knob need an extra push before turns register.
    # Re-assert it periodically so turns and presses always reach the app.
    focus_screen()


def start_edit_timer():
    global edit_timer
    if edit_timer is None and hasattr(lv, "timer_create"):
        edit_timer = lv.timer_create(keep_editing, 150, None)


def stop_edit_timer():
    global edit_timer
    if edit_timer is not None:
        try:
            edit_timer.delete()
        except Exception:
            try:
                edit_timer._del()
            except Exception:
                pass
        edit_timer = None


def new_screen():
    global scr
    if scr is None:
        scr = lv.obj()
        scr.set_style_bg_color(lv.color_hex(0x101418), 0)
        scr.set_style_pad_all(0, 0)
        scr.set_scrollbar_mode(lv.SCROLLBAR_MODE.OFF)
        if hasattr(lv.obj.FLAG, "SCROLL_WITH_ARROW"):
            scr.remove_flag(lv.obj.FLAG.SCROLL_WITH_ARROW)
        scr.add_event(on_event, lv.EVENT.ALL, None)
        lv.scr_load(scr)
        group = lv.group_get_default()
        if group:
            group.add_obj(scr)
    else:
        scr.clean()
    focus_screen()
    return scr


def header(text, color=0x1F6FEB):
    w, _ = get_resolution()
    bar = lv.obj(scr)
    bar.set_size(w, 36)
    bar.set_pos(0, 0)
    bar.set_style_radius(0, 0)
    bar.set_style_border_width(0, 0)
    bar.set_style_bg_color(lv.color_hex(color), 0)
    bar.set_style_pad_all(4, 0)
    t = lv.label(bar)
    t.set_text(text)
    t.set_style_text_font(lv.font_ascii_bold_22, 0)
    t.set_style_text_color(lv.color_hex(0xFFFFFF), 0)
    t.align(lv.ALIGN.LEFT_MID, 4, 0)
    return 36


def visible_count(avail, row_h):
    return max(1, avail // row_h)


def window_start(idx, count, total):
    # First index of a window of `count` items that keeps `idx` visible
    if total <= count:
        return 0
    return max(0, min(idx - count // 2, total - count))


def scroll_marker(top, avail, start, count, total):
    # Thin right-edge indicator of where the window sits in the full list
    if total <= count:
        return
    w, _ = get_resolution()
    track_h = avail - 4
    thumb_h = max(8, track_h * count // total)
    y = top + 2 + (track_h - thumb_h) * start // (total - count)
    bar = lv.obj(scr)
    bar.set_size(3, thumb_h)
    bar.set_pos(w - 4, y)
    bar.set_style_radius(1, 0)
    bar.set_style_border_width(0, 0)
    bar.set_style_bg_color(lv.color_hex(0x8B949E), 0)


def row_hint(node, top_level):
    # Right-hand text on a menu row: leader for apps, item count for groups
    if top_level and node.get("leaderKey") and not node.get("categories"):
        return node["leaderKey"]
    kids = node.get("categories")
    if kids:
        return "%d >" % len(kids)
    return str(len(node.get("bindings", [])))


def show_menu():
    global view
    view = "menu"
    if app_mgr:
        if path:
            app_mgr.leave_root_page()
        else:
            app_mgr.enter_root_page()
    new_screen()
    w, h = get_resolution()
    color = path_color()
    top = header(path_title(), color)
    items = children(node_at(path))
    row_h = 38
    avail = h - top - 16  # leave room for the hint
    count = visible_count(avail - 6, row_h)
    start = window_start(selected, count, len(items))
    for slot, i in enumerate(range(start, min(start + count, len(items)))):
        item = items[i]
        row = lv.obj(scr)
        row.set_size(w - 16, row_h - 4)
        row.set_pos(8, top + 6 + slot * row_h)
        row.set_style_radius(6, 0)
        row.set_style_border_width(0, 0)
        row.set_style_pad_all(0, 0)
        row.remove_flag(lv.obj.FLAG.SCROLLABLE)
        active = i == selected
        c = app_color(i) if not path else color
        row.set_style_bg_color(lv.color_hex(c if active else 0x22272E), 0)
        if not active:
            row.set_style_border_side(lv.BORDER_SIDE.LEFT, 0)
            row.set_style_border_width(5, 0)
            row.set_style_border_color(lv.color_hex(c), 0)
        lbl = lv.label(row)
        lbl.set_width(w - 100)
        lbl.set_long_mode(lv.label.LONG.DOT)
        lbl.set_text(item.get("name", "?"))
        lbl.set_style_text_font(lv.font_ascii_18, 0)
        lbl.set_style_text_color(lv.color_hex(0xFFFFFF), 0)
        lbl.align(lv.ALIGN.LEFT_MID, 10, 0)
        lead = lv.label(row)
        lead.set_text(row_hint(item, not path))
        lead.set_style_text_font(lv.font_ascii_14, 0)
        lead.set_style_text_color(lv.color_hex(0xC9D1D9), 0)
        lead.align(lv.ALIGN.RIGHT_MID, -10, 0)
    scroll_marker(top, avail, start, count, len(items))
    hint = lv.label(scr)
    hint.set_text("Turn: select   Press: open   Button: " + ("back" if path else "exit"))
    hint.set_style_text_font(lv.font_ascii_10, 0)
    hint.set_style_text_color(lv.color_hex(0x8B949E), 0)
    hint.align(lv.ALIGN.BOTTOM_MID, 0, -4)


def detail_items(node):
    # Everything on the detail screen, in scroll order. The leader banner
    # shows only when this node itself sets leaderKey.
    items = [("lead", None)] if node.get("leaderKey") else []
    for b in node.get("bindings", []):
        items.append(("bind", b))
    if node.get("note"):
        items.append(("note", node["note"]))
    return items


def key_column(node):
    # Width of the key column, sized to the longest key in this list
    longest = max([len(b.get("key", "")) for b in node.get("bindings", [])] or [1])
    return max(60, min(170, longest * 10 + 16))


def detail_count(node):
    _, h = get_resolution()
    extra = 14 if node.get("leaderKey") else 0  # banner is taller than a row
    return visible_count(h - 36 - 6 - extra, 24)


def show_detail():
    global view
    view = "detail"
    if app_mgr:
        app_mgr.leave_root_page()
    new_screen()
    w, h = get_resolution()
    node = node_at(path)
    color = path_color()
    top = header(path_title(), color)
    items = detail_items(node)
    row_h = 24
    count = detail_count(node)
    start = max(0, min(detail_top, len(items) - count))
    kx = key_column(node)
    y = top + 4
    for kind, val in items[start:start + count]:
        if kind == "lead":
            lead = lv.obj(scr)
            lead.set_size(w - 16, 34)
            lead.set_pos(8, y)
            lead.set_style_radius(6, 0)
            lead.set_style_border_width(2, 0)
            lead.set_style_border_color(lv.color_hex(color), 0)
            lead.set_style_bg_color(lv.color_hex(0x22272E), 0)
            lead.set_style_pad_all(0, 0)
            lead.remove_flag(lv.obj.FLAG.SCROLLABLE)
            lt = lv.label(lead)
            lt.set_text("LEADER")
            lt.set_style_text_font(lv.font_ascii_14, 0)
            lt.set_style_text_color(lv.color_hex(0x8B949E), 0)
            lt.align(lv.ALIGN.LEFT_MID, 8, 0)
            lk = lv.label(lead)
            lk.set_text(node.get("leaderKey", "-"))
            lk.set_style_text_font(lv.font_ascii_bold_22, 0)
            lk.set_style_text_color(lv.color_hex(color), 0)
            lk.align(lv.ALIGN.RIGHT_MID, -8, 0)
            y += 38
        elif kind == "bind":
            k = lv.label(scr)
            k.set_width(kx - 14)
            k.set_long_mode(lv.label.LONG.DOT)
            k.set_text(val.get("key", ""))
            k.set_style_text_font(lv.font_ascii_bold_18, 0)
            k.set_style_text_color(lv.color_hex(color), 0)
            k.set_pos(10, y)
            d = lv.label(scr)
            d.set_width(w - kx - 8)
            d.set_long_mode(lv.label.LONG.DOT)
            d.set_text(val.get("description", ""))
            d.set_style_text_font(lv.font_ascii_14, 0)
            d.set_style_text_color(lv.color_hex(0xE6EDF3), 0)
            d.set_pos(kx, y + 3)
            y += row_h
        else:
            n = lv.label(scr)
            n.set_width(w - 20)
            n.set_long_mode(lv.label.LONG.WRAP)
            n.set_text(val)
            n.set_style_text_font(lv.font_ascii_10, 0)
            n.set_style_text_color(lv.color_hex(0x8B949E), 0)
            n.set_pos(10, y + 4)
            y += row_h
        if y > h - row_h:
            break
    scroll_marker(top, h - top, start, count, len(items))


def scroll_detail(step):
    global detail_top
    node = node_at(path)
    last = max(0, len(detail_items(node)) - detail_count(node))
    new_top = max(0, min(last, detail_top + step))
    if new_top != detail_top:
        detail_top = new_top
        show_detail()


def enter(i):
    # Open child i of the current menu: a sub-menu or a bindings list
    global selected, detail_top
    remembered[tuple(path)] = i
    path.append(i)
    if children(node_at(path)):
        selected = remembered.get(tuple(path), 0)
        show_menu()
    else:
        detail_top = 0
        show_detail()


def back():
    # Go up one level, re-highlighting the row we came from
    global selected
    selected = path.pop()
    show_menu()


def on_key(e):
    global selected
    key = e.get_key()
    if view == "menu":
        n = len(children(node_at(path)))
        if key in CLOCKWISE_KEYS:  # clockwise / down
            selected = (selected + 1) % n
            show_menu()
        elif key in COUNTER_CLOCKWISE_KEYS:  # counter-clockwise / up
            selected = (selected - 1) % n
            show_menu()
        elif key == lv.KEY.ENTER:
            enter(selected)
        elif key == lv.KEY.ESC and path:  # back one level
            back()
            e.stop_processing()
        # ESC on the top list falls through to the system (exit app)
    else:
        if key == lv.KEY.ESC:  # button below the knob: back one level
            back()
            e.stop_processing()
        elif key in CLOCKWISE_KEYS:  # clockwise / down
            scroll_detail(1)
        elif key in COUNTER_CLOCKWISE_KEYS:  # counter-clockwise / up
            scroll_detail(-1)


def on_event(e):
    if scr is None:
        return
    code = e.get_code()
    if code == lv.EVENT.FOCUSED:
        group = lv.group_get_default()
        if group and not group.get_editing():
            group.set_editing(True)
    elif code == lv.EVENT.KEY:
        on_key(e)


async def on_boot(apm):
    global app_mgr
    app_mgr = apm


async def on_start():
    global data, selected
    data = load_data()
    if not data.get("apps"):
        data = DEFAULT_DATA
    del path[:]
    remembered.clear()
    selected = min(selected, len(data["apps"]) - 1)
    show_menu()
    start_edit_timer()


async def on_resume():
    focus_screen()
    start_edit_timer()


async def on_pause():
    # Another foreground activity (e.g. a system dialog) owns input now
    stop_edit_timer()


async def on_stop():
    global scr
    stop_edit_timer()
    old = scr
    scr = None
    if old:
        try:
            lv.group_remove_obj(old)
        except Exception:
            pass
        old.clean()
        if hasattr(old, "delete_async"):
            old.delete_async()
        elif hasattr(old, "del_async"):
            old.del_async()
    group = lv.group_get_default()
    if group and group.get_editing():
        group.set_editing(False)
    if app_mgr:
        app_mgr.leave_root_page()
