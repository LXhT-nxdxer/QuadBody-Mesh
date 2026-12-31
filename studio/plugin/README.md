# QuadBody Studio 侧栏（可选）

只用浏览器时无需安装此插件。侧栏用于查看摘要、填写草稿和跳转到本机控制台；启动任务、审批、验收和返工都需要用户在浏览器里确认。

## 首次使用

1. 在 Windows 上确认 `py -3 -V` 能启动 Python 3.10+。插件仅使用标准库。使用支持 MCP Apps 侧栏的 Antigravity App，与本机控制台在同一台电脑、同一用户下运行。
2. **推荐一键安装**：直接双击项目根目录的 `安装反重力侧栏.cmd`（自动执行 `agy plugin validate --strict` 校验并安装到当前用户的 Antigravity 插件目录）。
3. **或手动命令行安装**：在本目录中依次运行 `agy plugin validate --strict .` 与 `agy plugin install .`。无需另改全局 MCP 配置。请勿把会话文件、凭据或个人配置放入插件目录。
4. 先启动 QuadBody Studio 本机控制台（双击 `打开操控台.cmd`）。在 Antigravity App 侧栏的「+」菜单选择 **QuadBody Studio**，或在聊天中直接说「打开操控台侧栏」。首次建议使用「演练」库，核对库名后再填写草稿。
5. 转到浏览器，逐项核对工作区、首脑、参与成员、需求解析智能体、权限、模型与目标。保存草稿不会派单。关闭侧栏不等于停止已经在浏览器启动的任务。

## 遇到问题

- **只看到文字**：CLI、IDE 或未声明侧栏能力的宿主仅有文字入口。请使用 App 或直接进入本机浏览器。
- **看不到摘要**：确认本机控制台仍在运行。若有意设置了 `QUADBODY_STUDIO_HOME`，需让控制台与 App 使用同一目录。无需向页面粘贴任何令牌。
- **页面缺失或版本不匹配**：检查安装包是否包含单文件页面、本机服务与插件是否来自同一版。更新后重启插件的 MCP 服务，再关闭并重新打开面板。
- **停用**：在 App 的已安装插件列表中停用或卸载此插件，不需要删除本机任务库。

## 数据边界

`quadbody_open` 支持空参数，也可指定 `library`（`demo` 或 `live`）及 `id`。它不读取会话文件、任务或聊天记录。只有宿主同时声明 MCP Apps 和 Antigravity 的 `aux_pane` 能力时，才提供页面与下列侧栏工具：

| 工具 | 功能 |
| --- | --- |
| `quadbody_snapshot` | 获取选定库的摘要，不包含任务正文、结果正文、文件列表或工作区路径。 |
| `quadbody_draft` | 将填写的内容暂存到本机服务，仅返回浏览器核对链接。 |
| `quadbody_link` | 获取当前库、指定任务或任务树的本机链接。 |

工具可见性不是用户授权。桥接程序只请求当前会话的回环地址和固定接口，不接受自定义网址、命令或审批动作，不代用户启动浏览器。侧栏内容和草稿输入会经过宿主，请勿填入账号、口令或密钥。

参考：[Google Antigravity MCP Apps](https://antigravity.google/docs/mcp-apps/) · [Build plugins](https://antigravity.google/docs/build-plugins/) · [MCP 初始化与版本协商](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle)
