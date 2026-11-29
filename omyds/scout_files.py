"""只读文件工具。使用目录描述符逐层打开，避免检查后链接被替换。"""
import json
import os
from pathlib import Path
import stat

from .task_policy import TaskStopped


class ScoutFiles:
    def __init__(self, policy, budget):
        self.policy = policy
        self.budget = budget
        self.evidence = set()
        self.blocked = 0
        self.directory_cache = {}
        self.root_fd = os.open(policy.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)

    def close(self):
        os.close(self.root_fd)

    def open_path(self, relative, directory=False):
        # 每个路径分量都拒绝符号链接；整个任务固定使用创建时打开的根目录。
        fd = os.dup(self.root_fd)
        try:
            parts = relative.parts
            for index, part in enumerate(parts):
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                if index < len(parts) - 1 or directory:
                    flags |= os.O_DIRECTORY
                child = os.open(part, flags, dir_fd=fd)
                os.close(fd)
                fd = child
            return fd
        except BaseException:
            os.close(fd)
            raise

    def read_bytes(self, relative):
        self.budget.remaining()
        fd = self.open_path(relative)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("只支持普通文本文件")
            if info.st_nlink > 1:
                raise PermissionError("[信息]不读取硬链接文件")
            if info.st_size > self.policy.max_file_bytes:
                raise ValueError("文件超过单文件读取上限")
            self.budget.charge_read(info.st_size)
            with os.fdopen(fd, "rb", closefd=False) as source:
                raw = source.read(self.policy.max_file_bytes + 1)
            if len(raw) > info.st_size:
                self.budget.charge_read(len(raw) - info.st_size)
            if len(raw) > self.policy.max_file_bytes:
                raise ValueError("文件读取时超过大小上限")
            return raw
        finally:
            os.close(fd)

    def read_text(self, relative):
        raw = self.read_bytes(relative)
        if b"\x00" in raw:
            raise ValueError("不读取二进制文件")
        text = raw.decode("utf-8")
        self.evidence.add(relative.as_posix())
        return text

    def read_file(self, path, start_line=1, max_lines=120):
        relative = self.policy.check_path(path)
        lines = self.read_text(relative).splitlines()
        selected = lines[start_line - 1:start_line - 1 + max_lines]
        output = "\n".join(f"{start_line + i}: {line}" for i, line in enumerate(selected))
        if len(output) > 7500:
            output = output[:7500] + "\n[本次显示已截断]"
        return f"文件: {relative.as_posix()}；共 {len(lines)} 行\n{output}"

    def search_files(self, path, query):
        """文字子串搜索；不接受 shell 或正则表达式，结果标明是否完整。"""
        initial = self.policy.check_path(path)
        pending = [initial]
        matches = []
        visited = skipped = 0
        limited = False
        while pending:
            self.budget.remaining()
            if visited >= 1000 or len(matches) >= 30:
                limited = True
                break
            relative = pending.pop()
            visited += 1
            try:
                self.policy.check_path(str(relative))
                fd = self.open_path(relative)
                try:
                    is_directory = stat.S_ISDIR(os.fstat(fd).st_mode)
                    if is_directory:
                        with os.scandir(fd) as entries:
                            for entry in entries:
                                self.budget.remaining()
                                if len(pending) + visited >= 1000:
                                    limited = True
                                    break
                                pending.append(relative / entry.name)
                finally:
                    os.close(fd)
                if is_directory:
                    continue
                text = self.read_text(relative)
                for number, line in enumerate(text.splitlines(), 1):
                    if query in line:
                        matches.append(f"{relative.as_posix()}:{number}: {line[:180]}")
                        if len(matches) >= 30:
                            break
            except (OSError, ValueError, UnicodeError):
                skipped += 1
        if len(matches) >= 30:
            limited = True
        return ("\n".join(matches) or "未找到匹配项") + (
            f"\n[遍历 {visited} 项；跳过 {skipped} 项；"
            f"{'达到结果或遍历上限，不代表完整结果' if limited else '本次遍历结束'}]"
        )

    def list_directory(self, path, offset=0, limit=50):
        """只列一层名称与类型，不读取文件正文；分页沿用本任务的目录快照。"""
        relative = self.policy.check_path(path)
        self.budget.remaining()
        if relative not in self.directory_cache:
            entries, skipped, scan_limited = [], 0, False
            fd = self.open_path(relative, directory=True)
            try:
                if not stat.S_ISDIR(os.fstat(fd).st_mode):
                    raise ValueError("list_directory 需要目录路径")
                with os.scandir(fd) as listing:
                    for index, entry in enumerate(listing):
                        self.budget.remaining()
                        if index >= 2000:
                            scan_limited = True
                            break
                        try:
                            self.policy.check_path(str(relative / entry.name))
                            kind = ("symlink" if entry.is_symlink() else "directory"
                                    if entry.is_dir(follow_symlinks=False) else "file"
                                    if entry.is_file(follow_symlinks=False) else "special")
                            entries.append({"name": entry.name, "type": kind})
                        except (OSError, ValueError):
                            skipped += 1
            finally:
                os.close(fd)
            entries.sort(key=lambda item: item["name"])
            self.directory_cache[relative] = entries, skipped, scan_limited
        entries, skipped, scan_limited = self.directory_cache[relative]
        page = entries[offset:offset + limit]
        # 目录名可能很长，连同 JSON 转义后的字符数也要限制。
        result = {"path": str(relative), "entries": page, "next_offset": None,
                  "skipped": skipped, "scan_limited": scan_limited}
        while True:
            result["next_offset"] = offset + len(page) if offset + len(page) < len(entries) else None
            packed = json.dumps(result, ensure_ascii=False)
            if len(packed) <= 7500:
                self.evidence.add(str(relative))
                return packed
            if not page:
                raise ValueError("目录路径过长，请缩小路径范围")
            page.pop()

    @property
    def schemas(self):
        def schema(name, description, properties, required):
            return {"type": "function", "function": {
                "name": name, "description": description,
                "parameters": {"type": "object", "properties": properties,
                               "required": required, "additionalProperties": False}}}
        return [
            schema("read_file", "读取授权范围内 UTF-8 文本并返回行号", {
                "path": {"type": "string"}, "start_line": {"type": "integer", "minimum": 1},
                "max_lines": {"type": "integer", "minimum": 1, "maximum": 200}}, ["path"]),
            schema("search_files", "在授权路径内搜索文字子串，返回路径和行号", {
                "path": {"type": "string"}, "query": {"type": "string"}}, ["path", "query"]),
            schema("list_directory", "只列当前层的名称与类型，不读正文；用 next_offset 分页", {
                "path": {"type": "string"}, "offset": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100}}, ["path"]),
        ]

    def execute(self, call):
        self.budget.remaining()
        self.budget.tool_calls += 1
        if self.budget.tool_calls > self.policy.max_tool_calls:
            raise TaskStopped("已达到工具调用上限")
        try:
            name = call["function"]["name"]
            arguments = json.loads(call["function"]["arguments"])
            allowed = {"read_file": {"path", "start_line", "max_lines"},
                       "search_files": {"path", "query"},
                       "list_directory": {"path", "offset", "limit"}}
            if name not in allowed:
                raise PermissionError("[信息]仅允许读取、搜索、列目录，不能写入、联网或派生任务")
            if not isinstance(arguments, dict) or arguments.keys() - allowed[name]:
                raise ValueError("工具参数不符合只读接口")
            if not isinstance(arguments.get("path"), str):
                raise ValueError("path 必须是字符串")
            if name == "list_directory":
                for field, default, minimum, maximum in (("offset", 0, 0, 2000), ("limit", 50, 1, 100)):
                    value = arguments.get(field, default)
                    if type(value) is not int or not minimum <= value <= maximum:
                        raise ValueError(f"{field} 超出允许范围")
                return self.list_directory(**arguments)
            if name == "read_file":
                for field, default, maximum in (("start_line", 1, 1000000), ("max_lines", 120, 200)):
                    value = arguments.get(field, default)
                    if type(value) is not int or not 1 <= value <= maximum:
                        raise ValueError(f"{field} 超出允许范围")
                return self.read_file(**arguments)
            query = arguments.get("query")
            if not isinstance(query, str) or not 1 <= len(query) <= 200:
                raise ValueError("query 必须为 1–200 字符的文字")
            return self.search_files(**arguments)
        except (OSError, ValueError, KeyError) as exc:
            self.blocked += 1
            return f"只读工具未完成：{exc}"
