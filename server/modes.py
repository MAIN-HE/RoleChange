"""Mode restrictions and prompts shared by the desktop API and isolated worker."""
import json
from pathlib import Path
from typing import Literal

Mode = Literal["edit", "avatar"]
_ENGINES = {"edit": ("vidu", "xmax"), "avatar": ("vidu",)}
PERSONA = "你是一名友好的中文对话助手。请根据对方的发言，用自然、简洁的口语回答。"
DEFAULT_AVATAR_VOICE = "Serena"
AVATAR_VOICES = frozenset(json.loads(Path(__file__).with_name("avatar_voices.json").read_text(encoding="utf-8")))


def valid_avatar_voice(value):
    # Provider IDs are exact, including internal spaces and Unicode accents.
    return isinstance(value, str) and value in AVATAR_VOICES


def valid_mode(mode, provider):
    return isinstance(mode, str) and provider in _ENGINES.get(mode, ())


def uses_camera(mode):
    return mode == "edit"


def compose_prompt(mode, prompt, edit_instruction, *, provider=None, prompt_mode="supplement"):
    """Prepare only the submitted text. Drafts stay portable across engines."""
    text = prompt.strip()
    if mode == "avatar":
        return text or PERSONA
    if mode != "edit":
        raise ValueError("不支持的工作模式")
    if not text:
        return edit_instruction
    if prompt_mode == "supplement":
        return edit_instruction + "\n" + text
    if prompt_mode != "full" or not valid_mode(mode, provider):
        raise ValueError("不支持的提示词配置")
    if provider == "xmax":
        return prompt
    if "<Image1>" in text:
        return text
    if "参考图" in text:
        return text.replace("参考图", "<Image1>", 1)
    return "以 <Image1> 为角色参考。\n" + text
