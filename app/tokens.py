"""Token 估算与展示。

手机上跑不了 tiktoken（没有 ARM 轮子，也不该为它多打几十 MB），
所以这里用一个“字符类别加权”的轻量估算器：

* 汉字/假名/谚文      ≈ 0.75 token/字
* 中文标点            ≈ 1 token/个
* 拉丁字母单词        ≈ 1 token / 3.7 字符
* 数字串              ≈ 1 token / 3 字符
* 空白                ≈ 0.25 token/个

误差大约 ±15%，足够用来判断"这段话大概多少 token""上下文还剩多少"。
真正精确的数值以服务端返回的 usage 为准，界面里会用不同的前缀区分：
``≈`` 表示本地估算，``↑/↓`` 表示服务端真实用量。
"""

from __future__ import annotations

import re

_CJK = re.compile(
    "[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
    "\u3040-\u30ff\uac00-\ud7af]"
)
_CJK_PUNCT = set("，。、；：？！“”‘’（）《》〈〉【】「」『』〔〕…—～·：;,.!?\"'()[]{}<>")


def estimate_tokens(text):
    """估算一段文本的 token 数（向上取整，最少 1）。"""
    if not text:
        return 0
    total = 0.0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if _CJK.match(ch):
            total += 0.75
            i += 1
        elif ch in _CJK_PUNCT:
            total += 1.0
            i += 1
        elif ch.isspace():
            j = i
            while j < n and text[j].isspace():
                j += 1
            total += 0.25 * (j - i)
            i = j
        elif ch.isdigit():
            j = i
            while j < n and text[j].isdigit():
                j += 1
            total += max(1.0, (j - i) / 3.0)
            i = j
        elif ch.isalpha():
            j = i
            while j < n and text[j].isalpha():
                j += 1
            total += max(1.0, (j - i) / 3.7)
            i = j
        else:
            total += 0.4
            i += 1
    return max(1, int(round(total)))


def estimate_messages(messages, system_prompt=""):
    """估算一次请求的 prompt token：每条消息约 4 token 结构开销 + 3 token 结尾。"""
    total = 0
    if system_prompt:
        total += estimate_tokens(system_prompt) + 4
    for msg in messages or []:
        content = msg.get("content") or ""
        reasoning = msg.get("reasoning") or ""
        total += estimate_tokens(content) + 4
        if reasoning:
            # 部分服务商要求把思考内容回传，保守起见算进去
            total += estimate_tokens(reasoning)
    return total + 3


def format_tokens(n):
    """1234 -> 1.2k，1234567 -> 1.2M。"""
    try:
        n = int(n)
    except (TypeError, ValueError):
        return "0"
    if n < 1000:
        return str(n)
    if n < 1000000:
        value = n / 1000.0
        return ("%.1f" % value).rstrip("0").rstrip(".") + "k"
    value = n / 1000000.0
    return ("%.2f" % value).rstrip("0").rstrip(".") + "M"


def message_usage(msg):
    """返回单条消息的 (prompt, completion, total, 是否服务端真实值)。"""
    usage = (msg or {}).get("usage") or {}
    if usage.get("prompt_tokens") or usage.get("completion_tokens"):
        prompt = int(usage.get("prompt_tokens") or 0)
        completion = int(usage.get("completion_tokens") or 0)
        return prompt, completion, prompt + completion, True
    completion = estimate_tokens((msg or {}).get("content") or "")
    return 0, completion, completion, False


def message_reasoning_tokens(msg):
    """思考过程消耗的 token。

    服务端会在 completion_tokens_details.reasoning_tokens 里给出真实值；
    没有就按思考文本估一个（返回的第二个值表示是否为真实值）。
    """
    usage = (msg or {}).get("usage") or {}
    try:
        value = int(usage.get("reasoning_tokens") or 0)
    except (TypeError, ValueError):
        value = 0
    if value:
        return value, True
    reasoning = (msg or {}).get("reasoning") or ""
    if reasoning:
        return estimate_tokens(reasoning), False
    return 0, True


def conversation_stats(conv):
    """会话统计：累计输入/输出、上下文占用。"""
    prompt_total = 0
    completion_total = 0
    reasoning_total = 0
    for msg in (conv or {}).get("messages", []):
        if msg.get("role") != "assistant":
            continue
        prompt, completion, _total, real = message_usage(msg)
        prompt_total += prompt
        completion_total += completion
        reasoning_total += message_reasoning_tokens(msg)[0]
    last = 0
    messages = (conv or {}).get("messages", [])
    for msg in reversed(messages):
        if msg.get("role") == "assistant" and msg.get("usage"):
            usage = msg["usage"]
            last = int(usage.get("prompt_tokens") or 0) + int(usage.get("completion_tokens") or 0)
            break
    if not last:
        last = estimate_tokens("".join((m.get("content") or "") for m in messages))
    return {
        "prompt_tokens": prompt_total,
        "completion_tokens": completion_total,
        "reasoning_tokens": reasoning_total,
        "context_tokens": last,
        "messages": len(messages),
    }
