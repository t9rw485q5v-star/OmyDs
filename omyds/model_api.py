"""主会话与子任务共用 API 参数；不在这里显示 UI 或写入记忆。"""


def complete(client, api, messages, schemas, *, timeout=None, max_tokens=None):
    options = {}
    if schemas is not None:
        options["tools"] = schemas
    if api.get("thinking") in ("enabled", "disabled"):
        options["extra_body"] = {"thinking": {"type": api["thinking"]}}
    if max_tokens is not None:
        options["max_tokens"] = max_tokens
    if timeout is not None:
        client = client.with_options(timeout=timeout, max_retries=0)
    return client.chat.completions.create(
        model=api["model"], messages=messages, **options)
