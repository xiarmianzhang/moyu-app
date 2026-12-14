"""Markdown -> Kivy Label 富文本标记。

手机上没有浏览器内核，Kivy 的 Label 只认自己那套 markup
（``[b]`` ``[i]`` ``[color=#rrggbb]`` ``[size=..]``）。
这里把常见的 Markdown 语法翻译过去，够长文阅读用：
标题、粗体、斜体、行内代码、代码块、列表、引用、分割线、链接、表格。

按“块”返回（``to_kivy_blocks``），这样 UI 可以把长文拆成多个 Label，
避免单张纹理超过 GL 的 4096/8192 像素上限。
"""

from __future__ import annotations

import re

_PLACEHOLDER = "\x01%d\x01"
_HEADING_SIZES = {1: 1.55, 2: 1.38, 3: 1.22, 4: 1.12, 5: 1.05, 6: 1.0}
_CJK = re.compile("[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uff00-\uffef]")


def escape_markup(text):
    """转义成 Kivy markup 安全文本（& 必须最先处理）。"""
    text = (text or "").replace("&", "&amp;")
    text = text.replace("[", "&bl;").replace("]", "&br;")
    return text


def _join_paragraph(lines):
    """把源码里断行的段落接回去；中文之间不加空格。"""
    if not lines:
        return ""
    out = lines[0]
    for line in lines[1:]:
        if not out:
            out = line
            continue
        last = out[-1]
        first = line[0] if line else ""
        if last.isascii() and first.isascii():
            out += " " + line
        else:
            out += line
    return out


def inline(text, palette):
    """行内语法转换。先占位再整体转义，避免把生成的标签也转义掉。"""
    palette = palette or {}
    code_color = palette.get("code", "#7FD1AE")
    link_color = palette.get("link", "#7FA6FF")
    store = []

    def keep(markup):
        store.append(markup)
        return _PLACEHOLDER % (len(store) - 1)

    # 行内代码
    text = re.sub(
        r"`([^`\n]{1,300})`",
        lambda m: keep(_code_markup(m.group(1), code_color)),
        text,
    )
    # 图片 -> 只是文字提示（手机上看不了外链图）
    text = re.sub(
        r"!\[([^\]]*)\]\(([^)\s]+)[^)]*\)",
        lambda m: keep("[i][color=%s]［图片：%s］[/color][/i]" % (link_color, escape_markup(m.group(1) or "外链"))),
        text,
    )
    # 链接
    text = re.sub(
        r"\[([^\]\n]+)\]\(([^)\s]+)[^)]*\)",
        lambda m: keep("[u][color=%s]%s[/color][/u]" % (link_color, escape_markup(m.group(1)))),
        text,
    )
    # 裸链接
    text = re.sub(
        r"(?<![\w/])(https?://[^\s<>\)\]]+)",
        lambda m: keep("[u][color=%s]%s[/color][/u]" % (link_color, escape_markup(m.group(1)))),
        text,
    )
    # 粗体 / 斜体 / 删除线
    text = re.sub(r"\*\*([^*\n]+)\*\*", lambda m: keep("[b]%s[/b]" % escape_markup(m.group(1))), text)
    text = re.sub(r"__([^_\n]+)__", lambda m: keep("[b]%s[/b]" % escape_markup(m.group(1))), text)
    text = re.sub(r"(?<![\*\w])\*([^*\n]+)\*(?!\*)", lambda m: keep("[i]%s[/i]" % escape_markup(m.group(1))), text)
    text = re.sub(r"~~([^~\n]+)~~", lambda m: keep("[i]%s[/i]" % escape_markup(m.group(1))), text)

    text = escape_markup(text)
    for index, markup in enumerate(store):
        text = text.replace(_PLACEHOLDER % index, markup)
    return text


def _render_code(lines, palette):
    palette = palette or {}
    color = palette.get("code", "#7FD1AE")
    body = "\n".join(lines) or " "
    return _code_markup(body, color)


def _code_markup(text, color):
    """等宽字体没有汉字，含中文时退回默认中文字体，避免出现方框。"""
    escaped = escape_markup(text)
    if _CJK.search(text):
        return "[color=%s]%s[/color]" % (color, escaped)
    return "[font=Mono][color=%s]%s[/color][/font]" % (color, escaped)


def _render_table_row(stripped, palette):
    cells = [c.strip() for c in stripped.strip("|").split("|")]
    if all(re.fullmatch(r":?-{2,}:?", c or "-") for c in cells):
        return ""
    text = "  │  ".join(inline(cell, palette) for cell in cells)
    return "[color=%s]%s[/color]" % ((palette or {}).get("muted", "#8A93A6"), text)


def to_kivy_blocks(text, base_size=15.0, palette=None):
    """Markdown -> list[Kivy markup block]，每个 block 对应一个 Label。"""
    palette = palette or {}
    muted = palette.get("muted", "#8A93A6")
    blocks = []
    paragraph = []
    list_items = []
    code_lines = []
    in_code = False
    fence = "```"

    def flush_list():
        if list_items:
            blocks.append("\n".join(list_items))
            del list_items[:]

    def flush_paragraph():
        flush_list()
        if paragraph:
            blocks.append(inline(_join_paragraph(paragraph), palette))
            del paragraph[:]

    for raw in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw.strip().startswith(fence):
            if in_code:
                blocks.append(_render_code(code_lines, palette))
                code_lines = []
                in_code = False
            else:
                flush_paragraph()
                in_code = True
            continue
        if in_code:
            code_lines.append(raw)
            continue

        line = raw.rstrip()
        stripped = line.strip()
        if not stripped:
            flush_paragraph()
            continue

        heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if heading:
            flush_paragraph()
            level = len(heading.group(1))
            size = int(round(base_size * _HEADING_SIZES.get(level, 1.0)))
            blocks.append("[b][size=%d]%s[/size][/b]" % (size, inline(heading.group(2), palette)))
            continue

        if re.fullmatch(r"([-*_])\1{2,}", stripped):
            flush_paragraph()
            blocks.append("[color=%s]────────────────[/color]" % muted)
            continue

        if stripped.startswith(">"):
            flush_paragraph()
            body = stripped[1:].strip()
            blocks.append("[color=%s]▏ %s[/color]" % (muted, inline(body, palette)))
            continue

        bullet = re.match(r"^([-*+])\s+(.*)$", stripped)
        if bullet:
            flush_paragraph()
            list_items.append("•  " + inline(bullet.group(2), palette))
            continue

        ordered = re.match(r"^(\d{1,3}[.)])\s+(.*)$", stripped)
        if ordered:
            flush_paragraph()
            list_items.append("   %s %s" % (ordered.group(1), inline(ordered.group(2), palette)))
            continue

        if stripped.startswith("|") and stripped.count("|") >= 2:
            flush_paragraph()
            row = _render_table_row(stripped, palette)
            if row:
                blocks.append(row)
            continue

        paragraph.append(stripped)

    if in_code and code_lines:
        blocks.append(_render_code(code_lines, palette))
    flush_paragraph()
    flush_list()
    return [b for b in blocks if b.strip()]


def to_kivy_markup(text, base_size=15.0, palette=None):
    """整段转换（块之间用换行连接），用于需要单个 Label 的场合。"""
    return "\n\n".join(to_kivy_blocks(text, base_size=base_size, palette=palette))


def group_blocks(blocks, max_chars=900):
    """把若干 block 合进一个 Label，控制单张纹理高度。"""
    groups = []
    current = []
    size = 0
    separator = "\n\n"
    for block in blocks:
        length = len(block) + len(separator)
        if current and size + length > max_chars:
            groups.append(separator.join(current))
            current = [block]
            size = length
        else:
            current.append(block)
            size += length
    if current:
        groups.append(separator.join(current))
    return groups
