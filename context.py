"""上下文管理（三层防线：单次截断 -> 软水位清理工具输出 -> 硬水位/手动摘要压缩）。"""

import json

MAX_TOOL_CHARS = 8_000
KEEP_RECENT_TURNS = 4
PRUNE_TOKEN_THRESHOLD = 32_000
COMPACT_TOKEN_THRESHOLD = 48_000
PRUNED_PLACEHOLDER = "（较早的工具输出已清理，需要时可重新调用工具。）"

COMPACT_SYSTEM_PROMPT = (
    "你是一个严谨的技术对话摘要助手。请将下面的编程对话历史压缩成一份简洁的中文工作交接摘要，"
    "重点保留：1. 用户的核心目标；2. 已修改或创建的文件路径及改动要点；"
    "3. 已确认的关键结论、报错原因和待办事项。不要编造未发生的事情，控制在 500 字以内。"
)


def truncate_output(text: str, max_chars: int = MAX_TOOL_CHARS) -> str:
    """第 1 层：防止单次工具返回过长直接撑爆上下文。"""
    if len(text) <= max_chars:
        return text
    omitted = len(text) - max_chars
    return f"{text[:max_chars]}\n...（输出过长，已截断后 {omitted} 字符）"


def prune_old_tool_results(
    messages: list[dict],
    keep_recent_turns: int = KEEP_RECENT_TURNS,
) -> int:
    """第 2 层（软水位）：保留最近 N 轮完整工具输出，把更早的工具结果替换成占位符。"""
    user_indices = [i for i, msg in enumerate(messages) if msg.get("role") == "user"]
    if len(user_indices) <= keep_recent_turns:
        return 0

    cutoff = user_indices[-keep_recent_turns]
    pruned_count = 0
    for msg in messages[:cutoff]:
        if msg.get("role") == "tool" and msg.get("content") != PRUNED_PLACEHOLDER:
            msg["content"] = PRUNED_PLACEHOLDER
            pruned_count += 1
    return pruned_count


def _format_for_summary(messages: list[dict]) -> str:
    """将待压缩的历史消息整理成纯文本喂给摘要模型，避免触发工具协议校验。"""
    lines: list[str] = []
    for msg in messages:
        role = msg.get("role", "unknown")
        content = msg.get("content") or ""
        if role == "assistant" and msg.get("tool_calls"):
            names = [tc["function"]["name"] for tc in msg["tool_calls"]]
            lines.append(f"[assistant 调用工具]: {', '.join(names)}")
        if content:
            lines.append(f"[{role}]: {content[:1000]}")
    return "\n".join(lines)


def compact_messages(
    client,
    model: str,
    messages: list[dict],
    *,
    keep_recent_turns: int = 2,
) -> tuple[list[dict], bool]:
    """第 3 层（硬水位 / 手动 /compact）：调用模型把旧对话压成一条摘要。

    按 user 轮次边界切分，绝不拆散 assistant(tool_calls) 与后续 tool 结果。
    返回 (new_messages, compacted)。
    """
    if len(messages) <= 1:
        return messages, False

    user_indices = [i for i, msg in enumerate(messages) if msg.get("role") == "user"]
    if keep_recent_turns > 0:
        if len(user_indices) <= keep_recent_turns:
            return messages, False
        cutoff = user_indices[-keep_recent_turns]
    else:
        cutoff = len(messages)

    old_chunk = messages[1:cutoff]
    if not old_chunk:
        return messages, False

    transcript = _format_for_summary(old_chunk)
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": COMPACT_SYSTEM_PROMPT},
            {"role": "user", "content": f"请压缩以下对话记录：\n\n{transcript}"},
        ],
    )
    summary = (resp.choices[0].message.content or "").strip()
    if not summary:
        summary = json.dumps({"note": "摘要为空，已省略较早对话"}, ensure_ascii=False)

    new_messages = [
        messages[0],
        {"role": "user", "content": f"【较早对话摘要】\n{summary}"},
        {"role": "assistant", "content": "已了解较早对话摘要，我将基于此继续工作。"},
        *messages[cutoff:],
    ]
    return new_messages, True
