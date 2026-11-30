"""Deterministic screenshot planner for Bridge's simulated displays, not a general VLM."""

import re
from io import BytesIO

from PIL import Image, UnidentifiedImageError

TARGET_APPS = {
    "ios": ("Notes", "Photos", "Files", "Settings", "Clock", "Music"),
    "android": ("Keep", "Gallery", "Files", "Settings", "Clock", "Maps"),
}
DEFAULT_TASKS = (
    ("ios", "Open Notes"),
    ("android", "Open Keep"),
    ("linux", 'Type "Hello from Shark." in the terminal'),
    ("web", "Open Explore the workspace"),
)


def tap(x: float, y: float) -> dict:
    return {"action": "tap_absolute", "x": round(x * 32767), "y": round(y * 32767)}


def key(name: str) -> dict:
    return {"action": "press_key", "key": name}


def observe(target: str, png: bytes) -> str:
    """Identify simulator layouts by small flat-color regions, not fixed PNG identities."""
    with Image.open(BytesIO(png), formats=["PNG"]) as source:
        image = source.convert("RGB")
    w, h = image.size

    def sample(x, y):
        return image.getpixel((int(w * x), int(h * y)))

    if target in TARGET_APPS and sample(.02, .09) == (30, 42, 63):
        if sample(.09, .23) == (35, 51, 77) and sample(.70, .45) == (35, 51, 77):
            return "mobile home"
        if sample(.18, .32) == (35, 51, 77):
            return "open mobile app"
    if target == "linux" and sum(sample(x, y) == (17, 28, 49) for x, y in ((.68, .39), (.75, .58), (.50, .72))) >= 2:
        return "Linux text workspace"
    if target == "web" and sample(.85, .06) == (30, 42, 67):
        if sample(.5, .46) == (36, 54, 78):
            return "browser new tab"
        if sample(.5, .46) == (35, 51, 77):
            return "browser Explore page"
    return "unrecognized layout"


def plan(target: str, task: str, scene: str) -> tuple[str, list[dict]]:
    if scene == "unrecognized layout":
        raise ValueError("The keyless planner supports the simulated bridge scenes only. Use a configured VLM for other layouts.")
    words = set(re.findall(r"\w+", task.casefold()))
    writing = bool(words & {"type", "write", "enter", "input", "append", "paste", "set"})
    literal = re.search(r'"([^"]+)"|“([^”]+)”|\'([^\']+)\'', task)
    if literal:
        text = next(part for part in literal.groups() if part is not None)
    else:
        raw_text = re.search(r"\b(?:type|write|enter|input|append|paste)\s+(.+)", task, re.I)
        text = re.split(r"\s+(?:in|into|on)\s+(?:the\s+)?(?:(?:linux\s+)?(?:text\s+)?editor|(?:linux\s+)?terminal|notes|keep|address|search|text)", raw_text[1], maxsplit=1, flags=re.I)[0] if raw_text else "Hello from Shark."
    text_action = {"action": "type_text", "text": text[:1000]}
    if words & {"reset", "home", "escape", "back"} and not writing:
        return f"{scene} → return home", [key("Escape")]
    if target in TARGET_APPS:
        apps = TARGET_APPS[target]
        match = next((name for name in apps if name.casefold() in words), None)
        name = match or apps[0]
        index = apps.index(name)
        actions = []
        if scene == "open mobile app":
            actions.append(key("Escape"))
        actions.append(tap(.19 + (index % 3) * .30, .28 + (index // 3) * .194))
        if writing:
            actions.append(text_action)
        return f"{scene} → open {name}{' and type' if writing else ''}", actions
    if target == "linux":
        return f"{scene} → {'type the requested text' if writing else 'focus the editor'}", [tap(.45, .44)] + ([text_action] if writing else [])
    if writing or words & {"search", "address"}:
        return f"{scene} → focus the address bar and type", [tap(.25, .14), text_action]
    actions = ([key("Escape")] if scene == "browser Explore page" else []) + [tap(.50, .53)]
    return f"{scene} → open the Explore page", actions


def pixel_summary(before: bytes, after: bytes) -> tuple[bool, str]:
    """Compare decoded pixels so a PNG metadata change does not count as a display change."""
    if before == after:
        return False, "No pixel change"
    try:
        with Image.open(BytesIO(before), formats=["PNG"]) as original, Image.open(BytesIO(after), formats=["PNG"]) as current:
            if original.size != current.size:
                return True, "Frame dimensions changed"
            different = original.convert("RGB").tobytes() != current.convert("RGB").tobytes()
    except (UnidentifiedImageError, OSError):
        return False, "Could not compare the PNG frames"
    return different, "Frame changed · pixels verified" if different else "No pixel change"
