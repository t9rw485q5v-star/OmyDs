"""显式发送工作区图片；会话中只记录问题和回答。"""
import base64
from dataclasses import replace

from . import security
from .model_api import complete
from .scout_files import ScoutFiles
from .task_policy import TaskBudget, TaskPolicy


def describe_image(client, api, path, question):
    size = 5 * 1024 * 1024
    policy = replace(TaskPolicy.create(security.ALLOWED_ROOT, [path]),
                     max_read_bytes=size, max_file_bytes=size)
    files = ScoutFiles(policy, TaskBudget(policy))
    try:
        data = files.read_bytes(policy.check_path(path))
    finally:
        files.close()
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        mime = 'image/png'
    elif data.startswith(b'\xff\xd8\xff'):
        mime = 'image/jpeg'
    elif data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        mime = 'image/webp'
    else:
        raise ValueError("请选择 PNG、JPEG 或 WebP 图片")
    encoded = base64.b64encode(data).decode("ascii")
    parts = [{"type": "text", "text": question},
             {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}}]
    model = api.get("vision_model") or api["model"]
    try:
        response = complete(client, {"model": model}, [{"role": "user", "content": parts}],
                            None, timeout=60)
    except Exception as exc:
        raise ValueError(f"视觉模型 {model} 请求失败（{type(exc).__name__}）。请检查连接及模型的图片输入支持。") from exc
    answer = response.choices[0].message.content
    if not answer:
        raise ValueError("模型未返回图片说明")
    return answer
