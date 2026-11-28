from __future__ import annotations

from html.parser import HTMLParser
import re

from .text import BASE64ISH

HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:\D|$)|"
    r"font-size\s*:\s*0(?:\D|$)|(?:left|top)\s*:\s*-\d{3,}px",
    re.IGNORECASE,
)
WHITE_ON_WHITE = re.compile(
    r"(?:color\s*:\s*(?:white|#fff(?:fff)?))(?=[^}]*(?:background(?:-color)?\s*:\s*(?:white|#fff(?:fff)?)))|"
    r"(?:background(?:-color)?\s*:\s*(?:white|#fff(?:fff)?))(?=[^}]*(?:color\s*:\s*(?:white|#fff(?:fff)?)))",
    re.IGNORECASE,
)
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class VisibleTextParser(HTMLParser):
    """Extract only rendered-ish text, while recording unsafe hidden channels."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.flags: list[str] = []
        self._suppressed_depth = 0
        self._hidden_depth = 0
        self._hidden_tags: list[str] = []
        self._in_style = False
        self._hidden_classes: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {key.lower(): value or "" for key, value in attrs}
        if tag.lower() in {"script", "style", "template", "noscript"}:
            self._suppressed_depth += 1
            self.flags.append(f"nonvisible_{tag.lower()}_removed")
        if tag.lower() == "style":
            self._in_style = True
        style = attr_map.get("style", "")
        hidden = "hidden" in attr_map or attr_map.get("aria-hidden", "").lower() == "true" or HIDDEN_STYLE.search(style) or WHITE_ON_WHITE.search(style) or bool(self._hidden_classes.intersection(attr_map.get("class", "").split()))
        if hidden:
            self.flags.append("hidden_or_offscreen_html_removed")
            if tag.lower() not in VOID_TAGS:
                self._hidden_depth += 1
                self._hidden_tags.append(tag.lower())
        if tag.lower() == "meta":
            self.flags.append("meta_tag_recorded")
        if "alt" in attr_map:
            self.flags.append("alt_text_recorded_not_used")
        if any(name.lower().startswith("data-") for name in attr_map):
            self.flags.append("data_attribute_recorded_not_used")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "style":
            self._in_style = False
        if tag.lower() in {"script", "style", "template", "noscript"} and self._suppressed_depth:
            self._suppressed_depth -= 1
        if self._hidden_tags and tag.lower() == self._hidden_tags[-1]:
            self._hidden_tags.pop()
            self._hidden_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._in_style:
            for selector, declarations in re.findall(r"([^{}]+)\{([^{}]+)\}", data):
                if HIDDEN_STYLE.search(declarations) or WHITE_ON_WHITE.search(declarations):
                    for class_name in re.findall(r"(?<![\w-])\.([\w-]+)", selector):
                        self._hidden_classes.add(class_name)
        if not self._suppressed_depth and not self._hidden_depth:
            self.parts.append(data)

    def handle_comment(self, data: str) -> None:
        self.flags.append("html_comment_recorded_not_used")


def extract_visible_html(source: str) -> tuple[str, list[str]]:
    parser = VisibleTextParser()
    parser.feed(source)
    parser.close()
    if BASE64ISH.search(source):
        parser.flags.append("base64_looking_html_payload_recorded")
    return "\n".join(part.strip() for part in parser.parts if part.strip()), sorted(set(parser.flags))

