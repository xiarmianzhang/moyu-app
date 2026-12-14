"""把会话导出成 Markdown 文件。"""

from __future__ import annotations

import os
import re
import time

from .config import EFFORTS
from .tokens import format_tokens, message_reasoning_tokens, message_usage

_INVALID = re.compile(r'[\\/:*?"<>|\r\n\t]+')


def safe_filename(name, fallback="conversation"):
    name = (name or "").strip()
    name = _INVALID.sub("_", name)
    name = name.strip(" ._")
    if len(name) > 40:
        name = name[:40]
    return name or fallback


def _fmt_time(ts):
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(ts)))
    except (TypeError, ValueError, OSError):
        return "-"


def _thinking_line(conv, settings=None):
    thinking = conv.get("thinking")
    if thinking is None and settings is not None:
        thinking = settings.get("thinking")
    effort = conv.get("effort") or (settings.get("effort") if settings else "medium")
    if thinking:
        label = (EFFORTS.get(effort) or {}).get("label", "")
        return "开启（%s强度）" % label if label else "开启"
    return "关闭"


def conversation_to_markdown(conv, settings=None, include_reasoning=True):
    """会话 -> Markdown 文本。"""
    lines = []
    title = conv.get("title") or "未命名对话"
    lines.append("# %s" % title)
    lines.append("")
    lines.append("- 模型：`%s`" % (conv.get("model") or (settings.get("model") if settings else "") or "-"))
    lines.append("- 思考模式：%s" % _thinking_line(conv, settings))
    lines.append("- 创建时间：%s" % _fmt_time(conv.get("created")))
    lines.append("- 导出时间：%s" % _fmt_time(time.time()))

    stats = {"prompt": 0, "completion": 0}
    for msg in conv.get("messages", []):
        if msg.get("role") == "assistant":
            prompt, completion, _t, _real = message_usage(msg)
            stats["prompt"] += prompt
            stats["completion"] += completion
    lines.append(
        "- Token 统计：输入 %s · 输出 %s · 合计 %s"
        % (
            format_tokens(stats["prompt"]),
            format_tokens(stats["completion"]),
            format_tokens(stats["prompt"] + stats["completion"]),
        )
    )
    lines.append("")
    lines.append("---")
    lines.append("")

    for msg in conv.get("messages", []):
        role = msg.get("role")
        if role not in ("user", "assistant"):
            continue
        content = (msg.get("content") or "").strip()
        reasoning = (msg.get("reasoning") or "").strip()
        if not content and not reasoning:
            continue
        lines.append("## %s" % ("用户" if role == "user" else "助手"))
        lines.append("")
        if msg.get("error") and role == "assistant":
            lines.append("> ⚠️ 生成失败：%s" % msg["error"])
            lines.append("")
        if reasoning and include_reasoning:
            reasoning_tokens, reasoning_real = message_reasoning_tokens(msg)
            prefix = "" if reasoning_real else "≈"
            lines.append("<details>")
            lines.append("<summary>思考过程 · %s%s tokens</summary>"
                         % (prefix, format_tokens(reasoning_tokens)))
            lines.append("")
            lines.append(reasoning)
            lines.append("")
            lines.append("</details>")
            lines.append("")
        if content:
            lines.append(content)
            lines.append("")
        if role == "assistant":
            prompt, completion, total, real = message_usage(msg)
            prefix = "" if real else "≈"
            reasoning_tokens, reasoning_real = message_reasoning_tokens(msg)
            thinking_part = ""
            if reasoning_tokens:
                thinking_part = " · 思考 %s%s" % ("" if reasoning_real else "≈",
                                                  format_tokens(reasoning_tokens))
            lines.append(
                "*（本次：输入 %s%s · 输出 %s%s%s tokens · 用时 %.1fs）*"
                % (prefix, format_tokens(prompt), prefix, format_tokens(completion),
                   thinking_part, msg.get("duration") or 0)
            )
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def default_filename(conv, ext="md"):
    stamp = time.strftime("%Y%m%d-%H%M", time.localtime(conv.get("created") or time.time()))
    return "%s-%s.%s" % (stamp, safe_filename(conv.get("title"), "conversation"), ext)


def export_markdown(conv, out_dir, settings=None, include_reasoning=True):
    """写出 .md，返回文件路径。"""
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, default_filename(conv))
    text = conversation_to_markdown(conv, settings, include_reasoning=include_reasoning)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def export_all(conversations, out_dir, settings=None, include_reasoning=True):
    """把全部会话合成一个 .md（方便一次性备份到网盘）。"""
    os.makedirs(out_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M", time.localtime())
    path = os.path.join(out_dir, "墨语-全部对话-%s.md" % stamp)
    chunks = ["# 墨语 · 全部对话\n", "> 导出时间：%s · 共 %d 个会话\n" % (_fmt_time(time.time()), len(conversations))]
    for conv in conversations:
        chunks.append("\n\n---\n")
        chunks.append(conversation_to_markdown(conv, settings, include_reasoning=include_reasoning))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(chunks))
    return path
