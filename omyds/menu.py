"""会话菜单只返回现有命令；权限检查仍由原来的命令处理函数完成。"""
from prompt_toolkit import Application
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.mouse_events import MouseEventType


def choose(title, rows):
    """↑↓ 选择，Enter 或点击执行，Esc 返回。"""
    index = 0
    keys = KeyBindings()

    @keys.add('up')
    def previous(event):
        nonlocal index
        index = (index - 1) % len(rows)

    @keys.add('down')
    def following(event):
        nonlocal index
        index = (index + 1) % len(rows)

    @keys.add('enter')
    def accept(event):
        event.app.exit(result=rows[index][0])

    @keys.add('escape')
    @keys.add('c-c')
    @keys.add('c-d')
    def cancel(event):
        event.app.exit(result='')

    def on_click(value):
        def handle(event):
            if event.event_type == MouseEventType.MOUSE_UP:
                app.exit(result=value)
        return handle

    def content():
        fragments = [('bold ansiblue', title + '\n')]
        for n, (value, label) in enumerate(rows):
            marker = ' › ' if n == index else '   '
            fragments.append(('bold ansiblue' if n == index else '', marker + label, on_click(value)))
            fragments.append(('', '\n'))
        fragments.append(('dim', '↑↓ 选择   Enter 确定   Esc 返回'))
        return FormattedText(fragments)

    app = Application(layout=Layout(Window(FormattedTextControl(content, focusable=True), height=len(rows) + 2)),
                      key_bindings=keys, mouse_support=True, full_screen=False, erase_when_done=True)
    return app.run()


def action_menu(entry, executor, root, ask_path):
    mode = 'safe' if executor.mode.value == 'workspace' else executor.mode.value
    network = '开' if executor.web_enabled else '关'
    groups = [
        ('/menu-permission', f'[权限] {mode}'),
        ('/menu-workspace', f'[工作区] {root}'),
        ('/menu-network', f'[网络] {network}'),
        ('/menu-context', f'[上下文] {executor.max_context_chars:,} 字符'),
    ]
    options = {
        '/menu-permission': [('/safe', '/safe　工作区自动写入'), ('/ask', '/ask　写入前确认'),
                             ('/danger-full', '/danger-full　当前用户的宿主文件权限')],
        '/menu-workspace': [('path', '选择工作区…'), ('/reset-project-root', '恢复默认目录')],
        '/menu-network': [('/web on', '/web on　允许联网'), ('/web off', '/web off　关闭工具联网')],
        '/menu-context': [('/context', '查看当前用量'), ('/context 64000', '64,000 字符'),
                          ('/context 192000', '192,000 字符'), ('/context 320000', '320,000 字符')],
    }
    if entry not in options:
        entry = choose('会话设置', groups + [('/history', '历史记录'), ('/return', '返回会话列表')])
    if entry in options:
        entry = choose(dict(groups)[entry], options[entry])
    if entry == 'path':
        try:
            path = ask_path('工作区路径（留空取消）：').strip()
        except (KeyboardInterrupt, EOFError):
            return ''
        return '/set-project-root-in ' + path if path else ''
    return entry
