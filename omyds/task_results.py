"""主上下文的返回契约。限制序列化后的实际字符数，而不只限制正文。"""
import json
import re

MAX_RESULT_CHARS = 1200
MAX_REPORT_CHARS = 600
STATUSES = {"completed", "partial", "blocked", "limited", "cancelled", "failed"}


def shorten_report(text, limit):
    """优先留到句末或行末；没有边界时保留片段并明确加省略号。不是语义摘要。"""
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    prefix = text[:max(0, limit - 1)]
    boundaries = list(re.finditer(r'[。！？!?][”’"\']*|\.(?=\s)|\n', prefix))
    if boundaries:
        return prefix[:boundaries[-1].end()].rstrip() + '…'
    return prefix.rstrip() + '…'


def compact_result(result):
    report = str(result.get("report", ""))
    report_limit = 2400 if result.get("role") == "web" else MAX_REPORT_CHARS
    result_limit = 3600 if result.get("role") == "web" else MAX_RESULT_CHARS
    sources = list(result.get("evidence", []))
    reasons = []
    if len(report) > report_limit:
        reasons.append("report_limit")
    if len(sources) > 5 or result.get("evidence_omitted"):
        reasons.append("sources_limit")
    if result.get("model_truncated"):
        reasons.append("model_output_limit")
    envelope = {
        "task_id": str(result.get("task_id", ""))[:32],
        "status": result.get("status") if result.get("status") in STATUSES else "failed",
        "result": shorten_report(report, report_limit),
        "sources": sources[:5],
        "truncated": bool(reasons),
        "truncation": reasons,
    }
    if result.get("failure"):
        envelope["failure"] = str(result["failure"])[:32]
    # 完整记录仍在客户端；删减返回对象时明确标记，不能把截断结果当成功摘要。
    def encode():
        if envelope["truncated"] and envelope["status"] == "completed":
            envelope["status"] = "partial"
        return json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))

    while len(encode()) > result_limit:
        envelope["truncated"] = True
        if "result_limit" not in reasons:
            reasons.append("result_limit")
        if envelope["sources"]:
            envelope["sources"].pop()
        else:
            envelope["result"] = shorten_report(envelope["result"], len(envelope["result"]) - 50)
    return encode()
