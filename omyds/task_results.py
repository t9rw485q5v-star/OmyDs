"""主上下文的返回契约。限制序列化后的实际字符数，而不只限制正文。"""
import json

MAX_RESULT_CHARS = 1200
MAX_REPORT_CHARS = 600
STATUSES = {"completed", "partial", "blocked", "limited", "cancelled", "failed"}


def compact_result(result):
    report = str(result.get("report", ""))
    sources = list(result.get("evidence", []))
    truncated = len(report) > MAX_REPORT_CHARS or len(sources) > 5 or bool(result.get("evidence_omitted"))
    envelope = {
        "task_id": str(result.get("task_id", ""))[:32],
        "status": result.get("status") if result.get("status") in STATUSES else "failed",
        "result": report[:MAX_REPORT_CHARS],
        "sources": sources[:5],
        "truncated": truncated,
    }
    # 完整记录仍在客户端；删减返回对象时明确标记，不能把截断结果当成功摘要。
    def encode():
        if envelope["truncated"] and envelope["status"] == "completed":
            envelope["status"] = "partial"
        return json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))

    while len(encode()) > MAX_RESULT_CHARS:
        envelope["truncated"] = True
        if envelope["sources"]:
            envelope["sources"].pop()
        else:
            envelope["result"] = envelope["result"][:-50]
    return encode()
