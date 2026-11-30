"""Synthetic screens and externally captured PNG display sources."""

from dataclasses import dataclass, field
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from textwrap import wrap
from threading import Lock

from PIL import Image, ImageDraw, ImageFont


class FrameUnavailable(Exception):
    pass


class FileFrame:
    def __init__(self, path: Path, size: tuple[int, int]):
        self.path = path
        self.size = size
        self._lock = Lock()
        self._version = None
        self._png = b""

    def read(self) -> bytes:
        with self._lock:
            try:
                stat = self.path.stat()
                version = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
                if version != self._version:
                    with self.path.open("rb") as file:
                        png = file.read(32 * 1024 * 1024 + 1)
                    if len(png) > 32 * 1024 * 1024:
                        raise ValueError("PNG exceeds 32 MiB")
                    with Image.open(BytesIO(png), formats=["PNG"]) as image:
                        if image.size != self.size:
                            expected = "×".join(map(str, self.size))
                            actual = "×".join(map(str, image.size))
                            raise ValueError(f"capture size is {actual}; expected {expected}")
                        image.verify()
                    self._version, self._png = version, png
            except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
                raise FrameUnavailable(f"capture PNG is unavailable: {exc}") from exc
            return self._png


@lru_cache(maxsize=24)
def _font(size: int):
    return ImageFont.load_default(size=size)


@dataclass
class MockScreen:
    target: str
    size: tuple[int, int]
    view: str = field(init=False)
    text: str = ""
    history: list[str] = field(default_factory=list)
    focused: bool = False
    pointer: tuple[float, float] | None = None
    count: int = 0
    last_action: str = ""
    _lock: Lock = field(default_factory=Lock, repr=False)
    _png: bytes | None = field(default=None, repr=False)

    def __post_init__(self):
        self.view = self.home

    @property
    def home(self):
        return {"ios": "Home", "android": "Home", "linux": "Desktop", "web": "New tab"}[self.target]

    def read(self) -> bytes:
        with self._lock:
            if self._png is None:
                self._png = self._render()
            return self._png

    def apply(self, action: dict) -> dict:
        with self._lock:
            name = action["action"]
            if name == "tap_absolute":
                x, y = action["x"] / 32767, action["y"] / 32767
                self.pointer = (x, y)
                self._tap(x, y)
            elif name == "move_relative":
                x, y = self.pointer or (0.5, 0.5)
                w, h = self.size
                self.pointer = (max(0, min(1, x + action["dx"] / w)), max(0, min(1, y + action["dy"] / h)))
            elif name == "type_text":
                self._focus()
                if self.target == "linux":
                    for index, line in enumerate(action["text"].replace("\r\n", "\n").replace("\r", "\n").split("\n")):
                        if index:
                            self._terminal_enter()
                        self.text = (self.text + line)[-2048:]
                else:
                    self.text = (self.text + action["text"])[-2048:]
            elif name == "press_key":
                key = action["key"].lower()
                if key in {"esc", "escape", "home"}:
                    self.view, self.focused = self.home, False
                elif key in {"backspace", "delete"} and self.focused:
                    self.text = self.text[:-1]
                elif key in {"enter", "return"} and self.focused:
                    if self.target == "linux":
                        self._terminal_enter()
                    else:
                        self.text = (self.text + "\n")[-2048:]
                elif len(action["key"]) == 1 and self.focused:
                    self.text = (self.text + action["key"])[-2048:]
            self.last_action = name
            self.count += 1
            self._png = None
            state = {"screen": self.view, "text": self.text, "focused": self.focused, "action_count": self.count}
            if self.target == "linux":
                state["history"] = self.history.copy()
            return state

    def _terminal_enter(self):
        line = self.text
        self.text = ""
        arguments = line.strip().split(maxsplit=1)
        command = arguments[0] if arguments else ""
        if command == "clear":
            self.history.clear()
            return
        self.history.append(_PROMPT + line)
        if command == "help":
            self.history.append("Simulated commands: help, pwd, echo TEXT, clear")
        elif command == "pwd":
            self.history.append("/home/operator")
        elif command == "echo":
            self.history.append(arguments[1] if len(arguments) == 2 else "")
        elif command:
            self.history.append(f"Not available in the simulator: {command}")
        self.history = self.history[-16:]

    def _focus(self):
        if self.target in {"ios", "android"} and self.view == self.home:
            self.view = "Notes" if self.target == "ios" else "Keep"
        if self.target == "linux":
            self.view = "Terminal"
        self.focused = True

    def _tap(self, x: float, y: float):
        if self.target in {"ios", "android"}:
            if (y < 0.17 and self.view != self.home) or y > 0.92:
                self.view, self.focused = self.home, False
            elif self.view == self.home and 0.18 <= y <= 0.58:
                index = (1 if y >= 0.38 else 0) * 3 + min(2, int(x * 3))
                icons = _MOBILE_ICONS[self.target]
                self.view = icons[index][0]
                self.focused = index == 0
            elif self.view != self.home:
                self.focused = True
        elif self.target == "linux":
            if 0.11 <= x <= 0.86 and 0.22 <= y <= 0.84:
                self._focus()
            else:
                self.focused = False
        elif self.target == "web":
            if self.view == self.home and 0.18 <= x <= 0.82 and 0.43 <= y <= 0.68:
                self.view = "Explore"
                self.focused = False
            else:
                self.focused = y < 0.22 or self.view == "Explore"

    def _render(self) -> bytes:
        w, h = self.size
        target = self.target
        accent = {"ios": "#dfa95a", "android": "#a4d989", "linux": "#bda7f5", "web": "#79d8e5"}[target]
        screen = Image.new("RGB", self.size, "#101927")
        d = ImageDraw.Draw(screen)

        def box(coords, fill, radius=0, outline=None):
            x0, y0, x1, y1 = coords
            rect = (round(x0 * w), round(y0 * h), round(x1 * w), round(y1 * h))
            if radius:
                d.rounded_rectangle(rect, radius, fill=fill, outline=outline, width=2)
            else:
                d.rectangle(rect, fill=fill)

        def label(x, y, value, size, color="#f3f5ff", anchor="la"):
            d.text((round(x * w), round(y * h)), value, font=_font(size), fill=color, anchor=anchor)

        def paragraph(x, y, text, size, columns, rows):
            lines = []
            for line in text.split("\n"):
                lines.extend(wrap(line, columns, replace_whitespace=False) or [""])
            for index, line in enumerate(lines[-rows:]):
                label(x, y + (index * (size + 6) / h), line, size)

        muted = "#9eabc0"
        if target in {"ios", "android"}:
            box((0, 0, 1, 0.17), "#1e2a3f")
            label(0.06, 0.026, "9:41", 15)
            label(0.94, 0.026, "SIMULATED", 12, accent, "ra")
            label(0.07, 0.073, self.view, 32)
            label(0.07, 0.125, "iOS workspace" if target == "ios" else "Android workspace", 15, muted)
            if self.view == self.home:
                for index, (title, glyph) in enumerate(_MOBILE_ICONS[target]):
                    x = 0.07 + (index % 3) * 0.30
                    y = 0.216 + (index // 3) * 0.194
                    box((x, y, x + 0.24, y + 0.139), "#23334d", 16)
                    box((x + 0.07, y + 0.019, x + 0.17, y + 0.072), accent, 10)
                    label(x + 0.12, y + 0.045, glyph, 19, "#172139", "mm")
                    label(x + 0.12, y + 0.093, title, 15, anchor="ma")
                box((0.07, 0.71, 0.93, 0.84), "#1b273c", 18)
                label(0.11, 0.744, "PEBBLE MOBILE LAB", 15, accent)
                label(0.11, 0.781, "Tap an app to explore the demo.", 15, muted)
            else:
                label(0.07, 0.193, "Your workspace", 19, accent)
                box((0.07, 0.247, 0.93, 0.805), "#23334d", 16, accent if self.focused else None)
                if self.text:
                    paragraph(0.11, 0.28, self.text, 17, 30, 18)
                else:
                    label(0.11, 0.28, "Type something…", 17, muted)
            box((0.33, 0.954, 0.67, 0.961), muted, 4)
        elif target == "linux":
            box((0, 0, 1, 0.081), "#1c2740")
            label(0.04, 0.026, "Activities   /   Pebble Workstation", 19)
            label(0.96, 0.026, "SIMULATED DESKTOP", 14, accent, "ra")
            box((0.11, 0.18, 0.86, 0.84), "#1d2943", 20)
            box((0.13, 0.195, 0.84, 0.285), "#283653", 12)
            label(0.153, 0.224, "Terminal   /   Pebble lab", 20)
            box((0.13, 0.316, 0.84, 0.80), "#111c31", 10, accent if self.focused else None)
            label(0.158, 0.37, "Simulated shell · type help for commands", 17, muted)
            lines = [*self.history, _PROMPT + self.text + ("_" if self.focused else "")]
            paragraph(0.158, 0.47, "\n".join(lines), 17, 66, 8)
            label(0.04, 0.86, "KVM WORKSPACE  /  01", 15, accent)
        else:
            box((0, 0, 1, 0.18), "#1e2a43")
            box((0.021, 0.024, 0.30, 0.095), "#293952", 12)
            label(0.049, 0.045, self.view + "  /  Pebble Browser", 17)
            box((0.049, 0.113, 0.95, 0.167), "#101b2f", 12)
            label(0.065, 0.124, " ".join(self.text.split())[-80:] or "pebble.local/demo", 17, muted)
            label(0.5, 0.246, "Browsing workspace" if self.view == self.home else "Explore the workspace", 42, anchor="ma")
            label(0.5, 0.343, "A local browser simulator. No live websites are opened.", 19, muted, "ma")
            if self.view == self.home:
                box((0.19, 0.438, 0.82, 0.663), "#24364e", 22)
                label(0.50, 0.514, "Explore the workspace", 28, accent, "mm")
                label(0.50, 0.59, "Open the sample page", 17, muted, "mm")
            else:
                for index, (title, description) in enumerate((("Overview", "Local simulation"), ("Activity", "Shared KVM controls"), ("Displays", "Four independent targets"))):
                    left = 0.09 + 0.285 * index
                    box((left, 0.44, left + 0.25, 0.68), "#23334d", 20)
                    label(left + 0.026, 0.49, title, 24, accent)
                    label(left + 0.026, 0.568, description, 16, muted)
            label(0.5, 0.81, "SIMULATED BROWSER", 15, accent, "ma")

        if self.pointer is not None:
            x, y = self.pointer[0] * (w - 1), self.pointer[1] * (h - 1)
            d.ellipse((x - 9, y - 9, x + 9, y + 9), fill="#1a2231", outline=accent, width=2)
            d.ellipse((x - 2, y - 2, x + 2, y + 2), fill=accent)
        if self.count:
            label(0.06, 0.887 if target in {"ios", "android"} else 0.948, f"{self.last_action.replace('_', ' ')}  ·  {self.count}", 13, muted)
        buf = BytesIO()
        screen.save(buf, format="PNG")
        return buf.getvalue()


_PROMPT = "operator@pebble:~$ "

_MOBILE_ICONS = {
    "ios": (("Notes", "N"), ("Photos", "P"), ("Files", "F"), ("Settings", "S"), ("Clock", "C"), ("Music", "M")),
    "android": (("Keep", "K"), ("Gallery", "G"), ("Files", "F"), ("Settings", "S"), ("Clock", "C"), ("Maps", "M")),
}
