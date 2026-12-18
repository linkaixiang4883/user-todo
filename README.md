# user-todo

Hermes Agent 插件：面向人的待办清单：桌面侧栏 / 面板 + 仪表盘 + REST。只记用户本人行动/拍板；其他 profile 看不到待办，相关事项要直接说明完整内容。列表标题前会显示 `#id`，方便 agent 说“#123”时直接对上条目。

会话里可直接输入 `/user-todo` 纯文本查看（gateway / CLI / TUI 均可）：默认本项目 open；`all` 跨项目；`open|done|archived` 切状态；`/user-todo <编号>` 看单条全文 detail；`/user-todo help` 看用法。

## 安装

```bash
hermes plugins install linkaixiang4883/user-todo --enable
```

- 要求 Hermes `>=0.23.1`。
- 本仓库根目录就是插件；安装时不要再带子目录。
- 安装后按插件类型重启承载进程（dashboard / gateway / 桌面 App），详见安装文档。
- 从本地源码安装：`hermes plugins install "file://C:/path/to/user-todo" --enable`（Windows 上 `file://` 必须两斜杠）。

## 文档

- [API.md](API.md)：接口文档
- [AGENT-INSTALL.md](AGENT-INSTALL.md)：完整安装、依赖与验收步骤
- [CHANGELOG.md](CHANGELOG.md)：版本变更

## 版本

当前 `0.6.0`。状态数据写在 `$HERMES_HOME/plugin-data/user-todo/`，不写插件目录。
