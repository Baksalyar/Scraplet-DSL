from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .errors import MissingDependencyError


class HtmlNode(Protocol):
    def text(self) -> str:
        raise NotImplementedError

    def html(self) -> str:
        raise NotImplementedError

    def attr(self, name: str) -> str | None:
        raise NotImplementedError


class HtmlParser(Protocol):
    def select(self, html: str, selector: str) -> list[HtmlNode]:
        raise NotImplementedError


@dataclass(frozen=True)
class _LxmlNode:
    node: object

    def text(self) -> str:
        from lxml import etree

        return "".join(self.node.itertext()) if isinstance(self.node, etree._Element) else ""

    def html(self) -> str:
        from lxml import etree

        if isinstance(self.node, etree._Element):
            return etree.tostring(self.node, encoding="unicode")
        return ""

    def attr(self, name: str) -> str | None:
        return self.node.get(name) if hasattr(self.node, "get") else None


class LxmlHtmlParser:
    def __init__(self) -> None:
        try:
            import cssselect  # noqa: F401
            import lxml  # noqa: F401
        except Exception as exc:
            raise MissingDependencyError("lxml and cssselect are required") from exc

    def select(self, html: str, selector: str) -> list[HtmlNode]:
        from lxml import html as lxml_html

        root = lxml_html.fromstring(html)
        return [_LxmlNode(node) for node in root.cssselect(selector)]
