"""用户主动要求的本地展示，不发 API，不改 messages，不执行文件内容。"""
from .scout_files import ScoutFiles
from .task_policy import TaskPolicy, TaskBudget


def show_file(ui, root, path):
    policy = TaskPolicy.create(root, [path])
    files = ScoutFiles(policy, TaskBudget(policy))
    try:
        relative = policy.check_path(path)
        content = files.read_text(relative)
    finally:
        files.close()
    ui.say(f"本地原文 · {relative}（不加入模型上下文）", style="green")
    ui.say(content)
