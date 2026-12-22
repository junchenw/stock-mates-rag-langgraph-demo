from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Literal

from pydantic import BaseModel, ConfigDict

from stock_mates.retrieval.document_index import (
    DocumentIndexCode,
    DocumentIndexError,
    normalize_extracted_text,
)


_IGNORED_TAGS = frozenset({"script", "style", "noscript", "nav"})
_VOID_TAGS = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
)
_CONTENT_TAGS = frozenset({"p", "h1", "h2", "h3", "h4", "h5", "h6"})
_TOC_MARKERS = frozenset({"toc", "table-of-contents", "table_of_contents", "navigation"})


class SecHtmlBlock(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    ordinal: int
    kind: Literal["heading", "paragraph"]
    tag: Literal["p", "h1", "h2", "h3", "h4", "h5", "h6"]
    heading_level: int | None
    text: str


class _SecHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._stack: list[tuple[str, bool]] = []
        self._hidden_depth = 0
        self._active_tag: str | None = None
        self._active_text: list[str] = []
        self.blocks: list[SecHtmlBlock] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in _VOID_TAGS:
            if tag == "br" and self._hidden_depth == 0 and self._active_tag is not None:
                self._active_text.append(" ")
            return
        hidden = self._is_hidden(tag, attrs)
        self._stack.append((tag, hidden))
        if hidden:
            self._hidden_depth += 1
        if self._hidden_depth == 0 and tag in _CONTENT_TAGS:
            if self._active_tag is not None:
                raise DocumentIndexError(DocumentIndexCode.MALFORMED_INPUT)
            self._active_tag = tag
            self._active_text = []

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        self.handle_starttag(tag, attrs)
        if tag not in _VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self._hidden_depth == 0 and self._active_tag == tag:
            text = normalize_extracted_text("".join(self._active_text)).text
            if text:
                kind = "heading" if tag.startswith("h") else "paragraph"
                self.blocks.append(
                    SecHtmlBlock(
                        ordinal=len(self.blocks),
                        kind=kind,
                        tag=tag,
                        heading_level=int(tag[1]) if kind == "heading" else None,
                        text=text,
                    )
                )
            self._active_tag = None
            self._active_text = []
        if not self._stack:
            raise DocumentIndexError(DocumentIndexCode.MALFORMED_INPUT)
        open_tag, hidden = self._stack.pop()
        if open_tag != tag:
            raise DocumentIndexError(DocumentIndexCode.MALFORMED_INPUT)
        if hidden:
            self._hidden_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._hidden_depth == 0 and self._active_tag is not None:
            self._active_text.append(data)

    @staticmethod
    def _is_hidden(tag: str, attrs: list[tuple[str, str | None]]) -> bool:
        if tag in _IGNORED_TAGS:
            return True
        values = {name.lower(): value for name, value in attrs}
        if (values.get("role") or "").strip().lower() == "navigation":
            return True
        if "hidden" in values or (values.get("aria-hidden") or "").strip().lower() == "true":
            return True
        style = re.sub(r"\s+", "", (values.get("style") or "").lower())
        if "display:none" in style or "visibility:hidden" in style:
            return True
        markers = " ".join((values.get("id") or "", values.get("class") or "")).lower()
        tokens = {token for token in re.split(r"[^a-z0-9_-]+", markers) if token}
        return bool(tokens & _TOC_MARKERS)


def parse_sec_html_blocks(content: str) -> tuple[SecHtmlBlock, ...]:
    parser = _SecHtmlParser()
    try:
        parser.feed(content)
        parser.close()
    except DocumentIndexError:
        raise
    except Exception:
        raise DocumentIndexError(DocumentIndexCode.MALFORMED_INPUT) from None
    if parser._stack or parser._active_tag is not None:
        raise DocumentIndexError(DocumentIndexCode.MALFORMED_INPUT)
    return tuple(parser.blocks)
