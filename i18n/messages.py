"""
i18n/messages.py — agno-agent 系统消息多语言文案

所有直接回复 teamchat 的系统文案（非 LLM 生成内容）集中在此处维护。
调用方通过 get_msg(key, lang, **kwargs) 获取对应语言的文案。

支持的语言：
    en  — English（默认）
    zh  — 简体中文

用法示例：
    from i18n.messages import get_msg

    content = get_msg("reset_cancelled", lang)
    content = get_msg("error_occurred", lang, error=str(e))
    content = get_msg("attachment_unsupported", lang, url=e.url)
"""
from __future__ import annotations

# ── 文案库 ────────────────────────────────────────────────────────────────────
# 每个 key 对应一个 dict，key 为语言代码，value 为模板字符串（支持 str.format_map）
_MESSAGES: dict[str, dict[str, str]] = {

    # /reset — 取消成功
    "reset_cancelled": {
        "en": "⏹️ Current task has been cancelled.",
        "zh": "⏹️ 当前任务已取消。",
    },

    # /reset — 无正在运行的任务
    "reset_no_task": {
        "en": "No active task is running.",
        "zh": "当前没有正在运行的任务。",
    },

    # /clear — 当前会话历史清理成功
    "clear_done": {
        "en": "Current conversation history has been cleared.",
        "zh": "当前会话历史已清理。",
    },

    # /clear — 当前会话历史清理失败
    "clear_failed": {
        "en": "Failed to clear current conversation history: {error}",
        "zh": "清理当前会话历史失败：{error}",
    },

    # 附件类型不支持（PDF / Word / Excel 等非图片）
    "attachment_unsupported": {
        "en": (
            "Non-image attachments (PDF, Word, Excel, etc.) are not supported. "
            "Only images (jpg/jpeg/png/gif/webp) are accepted.\n"
            "URL: {url}"
        ),
        "zh": (
            "不支持非图片附件（PDF、Word、Excel 等），仅接受图片（jpg/jpeg/png/gif/webp）。\n"
            "URL: {url}"
        ),
    },

    # 附件加载失败（网络错误等）
    "attachment_load_failed": {
        "en": (
            "Failed to load attachment, cannot process this message.\n"
            "Reason: {reason}\n"
            "URL: {url}"
        ),
        "zh": (
            "附件加载失败，无法处理此消息。\n"
            "原因：{reason}\n"
            "URL: {url}"
        ),
    },

    # 推理异常兜底
    "error_occurred": {
        "en": "Sorry, an error occurred while processing your message: {error}",
        "zh": "抱歉，处理消息时发生了错误：{error}",
    },
}

_FALLBACK_LANG = "en"


def get_msg(key: str, lang: str = "en", **kwargs: object) -> str:
    """
    获取指定 key 在 lang 语言下的文案，并用 kwargs 填充模板变量。

    - lang 不在已知语言列表中时，自动回退到 'en'。
    - key 不存在时，返回 key 本身（避免崩溃）。
    """
    entry = _MESSAGES.get(key)
    if entry is None:
        return key
    template = entry.get(lang) or entry.get(_FALLBACK_LANG) or key
    return template.format_map(kwargs) if kwargs else template
