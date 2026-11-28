"""侦察任务的权限快照。模型只能申请路径，不能修改这里的权限和预算。"""
from dataclasses import dataclass
from pathlib import Path
import time
from . import security


class TaskStopped(RuntimeError):
    """任务达到预算或被取消；调用方必须停止，而不是换工具重试。"""


@dataclass(frozen=True)
class TaskPolicy:
    root: Path
    paths: tuple[Path, ...]  # 相对于 root；目录表示允许检查其中的文件。
    denied_paths: tuple[Path, ...] = ()
    directory_paths: tuple[Path, ...] = ()
    max_steps: int = 8
    max_tool_calls: int = 16
    max_read_bytes: int = 131072
    max_file_bytes: int = 65536
    max_context_chars: int = 72000
    timeout_seconds: int = 90

    @classmethod
    def create(cls, root, requested_paths, denied_paths=()):
        root = Path(root).resolve(strict=True)
        security.check_policy(root)
        if not root.is_dir():
            raise ValueError("任务根目录不存在")
        if not isinstance(requested_paths, list) or not 1 <= len(requested_paths) <= 8:
            raise ValueError("requested_paths 必须包含 1–8 个路径")
        policy = cls(root, (), tuple(Path(p) for p in denied_paths))
        scopes = []
        directories = []
        for value in requested_paths:
            relative = policy.relative_path(value)
            policy.check_sensitive(relative)
            # 第一版拒绝所有符号链接；不尝试猜测链接目标是否安全。
            current = root
            for part in relative.parts:
                current = current / part
                if current.is_symlink():
                    raise PermissionError("[信息]不跟随符号链接")
            if not current.exists():
                raise ValueError(f"任务路径不存在：{relative}")
            scopes.append(relative)
            if current.is_dir():
                directories.append(relative)
        return cls(root, tuple(dict.fromkeys(scopes)), policy.denied_paths, tuple(directories))

    def relative_path(self, value):
        if not isinstance(value, str) or not value.strip() or len(value) > 4096:
            raise ValueError("路径必须是非空字符串")
        path = Path(value)
        if ".." in path.parts:
            raise PermissionError("[信息]不允许路径穿越")
        if path.is_absolute():
            try:
                path = path.relative_to(self.root)
            except ValueError as exc:
                raise PermissionError("路径超出任务工作区") from exc
        return path

    def check_sensitive(self, relative):
        forbidden = security.FORBIDDEN_NAMES | {".git", ".omyds", ".venv", "__pycache__"}
        if any(part in forbidden or part.startswith(".env.") for part in relative.parts):
            raise PermissionError("[信息]不读取凭据、私人配置或内部状态目录")
        if relative.suffix.lower() in {".pem", ".key", ".p12", ".pfx"}:
            raise PermissionError("[信息]不读取密钥文件")
        absolute = self.root / relative
        security.check_policy(absolute)
        if any(absolute == p or absolute.is_relative_to(p) for p in self.denied_paths):
            raise PermissionError("用户已拒绝该范围，不能通过[信息]绕过")

    def check_path(self, value):
        relative = self.relative_path(value)
        self.check_sensitive(relative)
        if not any(relative == p or (p in self.directory_paths and relative.is_relative_to(p))
                   for p in self.paths):
            raise PermissionError("路径不在本次任务授权范围内")
        return relative


class TaskBudget:
    def __init__(self, policy):
        self.policy = policy
        self.deadline = time.monotonic() + policy.timeout_seconds
        self.read_bytes = 0
        self.tool_calls = 0
        self.cancelled = False

    def remaining(self):
        if self.cancelled:
            raise TaskStopped("任务已取消")
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TaskStopped("任务已超时")
        return remaining

    def charge_read(self, size):
        self.remaining()
        if self.read_bytes + size > self.policy.max_read_bytes:
            raise TaskStopped("已达到任务总读取量上限")
        self.read_bytes += size
