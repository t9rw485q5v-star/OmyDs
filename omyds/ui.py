from contextlib import contextmanager
from pathlib import Path
from prompt_toolkit import PromptSession
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.filters import Condition
from prompt_toolkit.history import FileHistory
from prompt_toolkit.lexers import Lexer
from prompt_toolkit.styles import Style
from prompt_toolkit.auto_suggest import AutoSuggest, Suggestion
from prompt_toolkit.application import get_app
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.mouse_events import MouseEventType
from .menu import action_menu, choose
from . import security
from .permissions import Mode, MODE_LABELS, network_label

COMMANDS = ["/image ", "/menu", "/ask", "/help", "/history", "/return", "/retry", "/permissions ",
            "/show-file ",
            "/safe", "/danger-full", "/web on", "/web off", "/web status", "/context ",
            "/set-project-root-in ", "/reset-project-root"]


class CommandAutoSuggest(AutoSuggest):
    def get_suggestion(self, buffer, document):
        text = document.text
        if text.startswith("/"):
            for cmd in COMMANDS + list(reversed(buffer.history.get_strings())):
                if cmd.startswith(text) and cmd != text:
                    return Suggestion(cmd[len(text):])
        return None


class CommandLexer(Lexer):
    def lex_document(self, document):
        is_command = document.text.lstrip().startswith("/")
        return lambda index: [("class:command" if is_command else "", document.lines[index])]


class CommandOnlyHistory(FileHistory):
    def append_string(self, string):
        if string.startswith("/") and string != "/":
            super().append_string(string)


def plain(value):
    """Do not let model/file output inject terminal escape sequences into approval UI."""
    return "".join(c if c in "\n\t" or (c.isprintable() and c not in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
                   else f"\\u{ord(c):04x}" for c in str(value))


class TerminalUI:
    def __init__(self):
        from rich.console import Console
        self.console = Console()
        self.mode = Mode.WORKSPACE
        self.web_enabled = False
        self.draft = ""
        self.click_toolbar = False
        self.session = PromptSession(
            history=CommandOnlyHistory(str(Path.home() / ".omyds_history")),
            auto_suggest=CommandAutoSuggest(), lexer=CommandLexer(),
            style=Style.from_dict({"command": "ansiyellow", "workspace": "ansigreen",
                                  "input-band": "bg:#34374d fg:#e1e5f5", "bottom-toolbar": "noreverse bg:default fg:default",
                                  "bottom-toolbar.text": "noreverse", "ask": "ansiyellow", "danger": "bold ansired"}))

    def select_home(self, sessions, greeting=""):
        from importlib.metadata import PackageNotFoundError, version
        from rich.align import Align
        from rich.table import Table
        from rich.text import Text
        from .logo import LOGO

        width = self.console.width
        artwork = Text.from_ansi(LOGO.strip()) if width >= 50 else Text("OmyDs", style="bold blue")
        self.console.print(Align.center(artwork))
        try:
            self.console.print(Align.center(Text("v" + version("omyds"), style="dim")))
        except PackageNotFoundError:
            pass
        self.console.print(Align.center(Text("=== 欢迎来到 OmyDs~ ===", style="blue")))
        self.console.print()
        if greeting.strip():
            for line in plain(greeting.strip()).splitlines():
                for row in Text(line).wrap(self.console, self.console.width):
                    self.console.print(Align.center(row))
        shortcuts = Table.grid(padding=(0, 2))
        shortcuts.add_column(style="yellow")
        shortcuts.add_column()
        shortcuts.add_row("Enter", "新建对话")
        if sessions:
            shortcuts.add_row("s", f"打开历史会话（{len(sessions)}）")
        shortcuts.add_row("q", "退出")
        self.console.print()
        self.console.print(Align.center(shortcuts))
        self.console.print()
        while True:
            choice = self.prompt("  › ")
            if choice.lower() != "s" or not sessions:
                return choice
            rows = [(str(i), plain(name)) for i, name in enumerate(sessions, 1)]
            selected = choose("历史会话", rows)
            if selected:
                return selected

    def set_mode(self, mode, web_enabled=False):
        self.mode = mode
        self.web_enabled = web_enabled

    def choose_action(self, entry, executor, root):
        return action_menu(entry, executor, plain(root), self.prompt)

    def prompt(self, text):
        if text != "\n >> ":
            return self.session.prompt(text, mouse_support=False, bottom_toolbar="",
                                       key_bindings=KeyBindings()).strip()
        keys = KeyBindings()

        def open_menu(command):
            app = get_app()
            self.draft = app.current_buffer.text
            app.exit(result=command)

        @keys.add('escape', 'enter')
        def insert_newline(event):
            event.current_buffer.insert_text("\n")

        @keys.add('f1')
        def help_key(event):
            open_menu('/help')

        @keys.add('f2')
        def settings(event):
            open_menu('/menu')

        @keys.add('f3')
        def toggle_click(event):
            self.click_toolbar = not self.click_toolbar

        def button(label, command, style):
            def click(event):
                if event.event_type == MouseEventType.MOUSE_UP:
                    open_menu(command)
            return (style, label, click)

        mode = 'safe' if self.mode == Mode.WORKSPACE else self.mode.value
        network = '开' if self.web_enabled else '关'
        def toolbar():
            hint = 'F3 恢复滚动' if self.click_toolbar else 'F3 启用点击'
            return FormattedText([
                button(f'权限 {mode}   ', '/menu-permission', 'ansired' if self.mode == Mode.DANGER_FULL else 'ansiblue'),
                button(f'网络 {network}   ', '/menu-network', 'ansigreen' if self.web_enabled else 'dim'),
                button(f'工作区 {plain(security.ALLOWED_ROOT.name or "/")}   ', '/menu-workspace', 'ansigreen'),
                button('F1 帮助   ', '/help', 'dim'),
                button(f'F2 菜单 · {hint}', '/menu', 'dim'),
            ])
        draft, self.draft = self.draft, ''
        return self.session.prompt(FormattedText([('class:input-band fg:#8ddcff bold', '▏ omyds> ')]), default=draft,
                                   
                                   bottom_toolbar=toolbar, mouse_support=Condition(lambda: self.click_toolbar), key_bindings=keys).strip()

    def say(self, text, style=None):
        self.console.print(plain(text), style=style, markup=False, highlight=False)

    def help(self):
        from rich.table import Table
        from rich.text import Text
        table = Table(title=Text("OmyDs 帮助", style="bold blue"), box=None,
                      padding=(0, 2), show_header=True, header_style="bold", expand=False)
        table.add_column("命令", style="yellow", overflow="fold")
        table.add_column("说明", overflow="fold")
        for command, description in [
            ("Alt+Enter", "换行，Enter 发送"),
            ("/image <路径>", "发送工作区图片到视觉模型"),
            ("/help 或 F1", "显示帮助"),
            ("/history", "查看会话历史"),
            ("/return", "返回会话菜单"),
            ("/retry", "继续未完成的请求"),
            ("/menu 或 F2", "权限、工作区、网络、上下文"),
            ("/show-file <路径>", "原文只在本地显示，不进入模型上下文"),
            ("自然语言委派", "如：让[信息]检查 src 中的读取逻辑"),
            ("/permissions", "查看权限与工作区"),
            ("/ask", "写入、命令逐次确认"),
            ("/safe", "工作区自动模式"),
            ("/web on|off|status", "[网络]与沙箱命令联网开关"),
            ("/context [字符数]", "查看上下文 / 调整本会话预算"),
            ("/danger-full", "宿主机模式（需确认）"),
            ("/set-project-root-in <路径>", "切换工作区"),
            ("/reset-project-root", "恢复默认工作区"),
            ("exit / quit", "退出程序"),
        ]:
            table.add_row(command, description)
        self.console.print()
        self.console.print(table)
        self.say("\n切换权限、网络和目录均保留会话；/safe 保留沙箱联网设置。", style="dim")

    def answer(self, content):
        from rich.markdown import Markdown
        self.say("\nOmyDs >", style="blue")
        self.console.print(Markdown(plain(content)))

    @contextmanager
    def busy(self):
        with self.console.status("思考中…"):
            yield

    def show_permissions(self, mode, root, detailed=False, web_enabled=False):
        self.say(f"模式: {MODE_LABELS[mode]} · 联网: {network_label(mode, web_enabled)}",
                 style="bold red" if mode == Mode.DANGER_FULL else "green")
        self.say(f"工作区: {root}", style="green")
        self.say(f"[网络]: {'公开网页，限任务域名' if web_enabled else '联网关闭'}", style="green")
        if not detailed:
            return
        if mode == Mode.DANGER_FULL:
            self.say("工作区仅决定初始目录，不限制访问范围。/safe 切回隔离；不会自动使用 sudo。")
        else:
            self.say("工作区是真实可写目录（含隐藏文件），不是副本；工具可以删除其中的数据。")
            self.say("命令挂载工作区与只读运行文件；越界文件工具访问需单次确认。")
            self.say("/web on 允许命令联网（含本机和局域网），可发送可读取的数据；/web off 关闭。")

    def confirm_danger(self, root):
        self.say("\n启用 DANGER-FULL", style="bold red")
        self.say(f"当前目录: {root}", style="green")
        self.say("解除工作区限制：可读写个人文件（含凭据）、修改 OmyDs。联网由网络开关控制。")
        self.say("仅当前会话，不授予 sudo。/safe 切回；已执行的修改不会撤销。")
        return self.prompt("为本会话启用？[y/N] ").lower() == "y"

    def describe_tool(self, name, arguments, root, mode, outside, web_enabled=False):
        from rich.panel import Panel
        from rich.text import Text
        body = Text()
        rows = [
            ("工具", name),
            ("目的", arguments["purpose"]),
            ("预计影响", arguments["impact"]),

        ]
        if name == "delegate_task":
            is_web = arguments.get("role", "scout") == "web"
            rows += [("角色", "[网络] · 网页只读 · 无文件/shell 工具" if is_web else "[信息] · 文件只读 · 独立上下文"),
                     ("任务", arguments["task"]),
                     ("申请范围", str(arguments.get("requested_urls" if is_web else "requested_paths", [])))]
            if is_web:
                rows += [("客户端边界", "仅公网 HTTP(S) GET、限定域名；无登录凭据，不访问内网")]
        elif name == "run_command":
            rows += [("目录", str(root)), ("联网权限", network_label(mode, web_enabled)),
                     ("命令", arguments["command"])]
            if mode == Mode.DANGER_FULL and not web_enabled:
                rows.append(("执行环境", "离线工作区沙箱"))
        else:
            rows += [("路径", arguments.get("path", ""))]
            if outside:
                rows += [("范围", "工作区外")]
            if name == "write_file":
                rows += [("操作", "追加到文件末尾" if arguments.get("mode") == "append" else "覆盖整个文件"),
                         ("长度", f"{len(arguments['content'])} 字符")]
            elif name == "read_file":
                rows += [("操作", "读取内容并回传给模型服务")]
        for label, value in rows:
            body.append(f"{label}: ", style="bold")
            body.append(plain(value), style="yellow" if label == "命令" else None)
            body.append("\n")
        self.console.print(Panel(body, title=f"{name} · {mode.value}", subtitle="目的与预计影响由模型说明", border_style="yellow", expand=False))
        if name == "write_file":
            content = arguments["content"]
            needs_confirmation = mode != Mode.DANGER_FULL and (outside or mode == Mode.ASK)
            if needs_confirmation:
                self.say("写入预览:", style="yellow")
                self.say(content[:2000])
                if len(content) > 2000:
                    self.say("（已截断；输入 v 查看完整内容）", style="dim")

    def confirm_tool(self, name, arguments, root, outside=False):
        while True:
            options = "[y/N，v查看全文]" if name == "write_file" else "[y/N]"
            choice = self.prompt(f"允许本次操作？{options} ").lower()
            if choice == "v" and name == "write_file":
                self.say(arguments["content"])
                continue
            return choice == "y"

    def history(self, messages):
        from rich.markdown import Markdown
        self.say("\n=== 当前会话历史 ===", style="bold blue")
        for m in messages:
            role = m.get("role")
            if role == "system":
                continue
            label, style = {
                "user": ("你 >", "green"), "assistant": ("OmyDs >", "blue"),
                "tool": ("工具结果 >", "yellow"),
            }.get(role, (str(role), "dim"))
            self.say(f"\n{label}", style=style)
            content = plain(m.get("content") or "")
            if role == "assistant":
                for call in m.get("tool_calls") or []:
                    self.say(f"  调用工具: {call['function']['name']}", style="yellow")
                if content:
                    self.console.print(Markdown(content))
            else:
                # Never show hidden reasoning_content; keep conversational text complete.
                if role == "tool" and len(content) > 4000:
                    content = content[:4000] + "\n（工具结果显示已截断）"
                self.say(content)
        self.say("\n=== 历史结束 ===", style="dim")
