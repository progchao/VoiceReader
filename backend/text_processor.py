"""文本净化与智能自然断句分段（杜绝纯符号触发 edge-tts NoAudioReceived 错误）"""

import re

# 至少包含一个中文字符、英文字母或数字才视为可发音文本
SPEAKABLE_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")

# 常见不可读装饰符号（项目符号、星标、箭头、方框等）
DECORATIVE_RE = re.compile(r"[•★☆●○◆◇■□▪▫▶▷▸▹►◄✓✔✕✖✗✘➜➔➝➞➤➥➦➧➨✨🚀🔥💡📌📋🎯🛠️🔌📸🤝📄🎙️⏸▶⏹🔄🎧☑️]+")


def is_speakable(text: str) -> bool:
    return bool(text and SPEAKABLE_RE.search(text))


def clean_text_for_speech(text: str) -> str:
    """将 Markdown / 富文本清理为适合语音合成的自然文本"""
    if not text:
        return ""
    # 1. 多行代码块略过
    text = re.sub(r"```[\s\S]*?```", "，代码部分略过，", text)
    # 2. 移除 HTML 标签
    text = re.sub(r"<[^>]+>", "", text)
    # 3. Markdown 链接 [文本](URL) -> 文本
    text = re.sub(r"!?\[([^\]]*)\]\([^)]+\)", r"\1", text)
    # 4. 移除裸链接
    text = re.sub(r"(?:https?|file)://\S+", "", text)
    # 5. 移除表格分隔行
    text = re.sub(r"^\s*\|?[\s:|-]+\|[\s:|-]*$", "", text, flags=re.MULTILINE)
    # 6. 表格竖线转为停顿
    text = text.replace("|", "，")
    # 7. 移除 Markdown 标题/引用/列表前缀与行内格式符号
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*[-*+>]\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"[*_`~]+", "", text)
    text = re.sub(r"^[-=]{3,}\s*$", "", text, flags=re.MULTILINE)
    # 8. 清理不可读装饰符号与破折号
    text = DECORATIVE_RE.sub(" ", text)
    text = re.sub(r"[—–]{2,}", "，", text)
    # 9. 规整空白与连续标点
    text = re.sub(r"\n{2,}", "。\n", text)
    text = re.sub(r"\n", "，", text)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"[，,、]{2,}", "，", text)
    text = re.sub(r"[。.]{2,}", "。", text)
    text = re.sub(r"[，,]\s*[。.]", "。", text)
    text = re.sub(r"[。.]\s*[，,]", "。", text)
    return text.strip(" ，。,\t\r\n")


def split_text_smartly(text: str, target_chars: int = 260) -> list[str]:
    """按自然句界切分长文本，首段略短以便 ~1 秒内起播，并过滤所有不可发音片段"""
    cleaned = clean_text_for_speech(text)
    if not cleaned:
        return []
    target_chars = max(80, int(target_chars or 260))

    raw_sentences = re.split(r"(?<=[。！？；!?;\n])", cleaned)
    sentences: list[str] = []
    for s in raw_sentences:
        s = s.strip()
        if not is_speakable(s):
            continue
        if len(s) > target_chars * 1.4:
            sub_parts = re.split(r"(?<=[，,、：:])", s)
            buf = ""
            for sp in sub_parts:
                if not sp:
                    continue
                if buf and len(buf) + len(sp) > target_chars:
                    if is_speakable(buf.strip()):
                        sentences.append(buf.strip())
                    buf = sp
                else:
                    buf += sp
            if buf.strip():
                rem = buf.strip()
                while len(rem) > target_chars * 1.4:
                    part = rem[:target_chars].strip()
                    if is_speakable(part):
                        sentences.append(part)
                    rem = rem[target_chars:].strip()
                if is_speakable(rem):
                    sentences.append(rem)
        else:
            sentences.append(s)

    chunks: list[str] = []
    buf = ""
    for sent in sentences:
        # 第 1 段控制在 150 字以内，缩短首字延迟
        limit = min(150, target_chars) if not chunks else target_chars
        if buf and len(buf) + len(sent) > limit:
            if is_speakable(buf):
                chunks.append(buf.strip())
            buf = sent
        else:
            if buf and buf[-1].isascii() and sent[0].isascii():
                buf = f"{buf} {sent}"
            else:
                buf = f"{buf}{sent}"
    if is_speakable(buf):
        chunks.append(buf.strip())

    return chunks
