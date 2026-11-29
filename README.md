# OmyDs

简体中文 · [English](README.en.md)

OmyDs 是一个 Linux 终端 AI 工具。可以保存对话、跨会话保留记忆，也可以让助手在选定的工作区里查文件、读网页和运行命令。

## 安装与启动

准备好 uv 和支持工具调用的模型 API。工作区命令隔离需要 bubblewrap，宿主机命令需要 util-linux 的 setpriv。项目使用 Python 3.11 或更高版本。

在项目根目录运行一次：

```sh
uv sync --locked
mkdir -p ~/.local/bin
chmod +x bin/omyds
ln -s "$PWD/bin/omyds" ~/.local/bin/omyds
```

首次使用时，把 `config.example.toml` 复制为同目录的 `config.toml`，填写服务地址、模型名和 API 密钥。已有配置可直接沿用。将 `~/.local/bin` 加入 PATH（fish 可运行 `fish_add_path ~/.local/bin`），之后在任意目录输入 `omyds`。开发时也可以运行 `uv run OmyDs`。

## 日常使用

回车新建对话，输入 s 选择旧会话。对话中 Enter 发送，Alt+Enter 换行，F1 查看帮助，F2 打开设置菜单。菜单显示当前权限、网络和工作区。默认工作区是项目中的 sandbox，可在菜单里更换。

小文件可以直接读取，多文件阅读和搜索可交给只读子代理。开启网页权限后可读取给定的公开链接。使用 `/image 图片路径` 可将选中的工作区图片发送给视觉模型。模型请求会把相应内容发送到配置的 API 服务。

## 数据与升级

会话位于 `~/.omyds/sessions/`，长期记忆位于 `~/.omyds/memory.md`，命令历史位于 `~/.omyds_history`。同一系统用户从其他目录启动也使用这些路径。个人配置和可选的 `agent.md` 位于项目目录。升级时保留它们和 sandbox 中的工作文件；移动项目后需重新建立启动链接。

MIT 许可证，见 [LICENSE](LICENSE)。
