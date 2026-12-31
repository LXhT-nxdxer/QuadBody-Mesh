---
name: quadbody-studio-panel
description: >-
  在 Antigravity 侧栏打开完整版 QuadBody Studio 可视化多智能体操控台。当用户说“打开操控台”“打开侧栏”“查看任务进度/审批”或需要在侧栏直接建单与管理协作任务时使用。
---

# QuadBody Studio 完整侧栏入口

当用户希望在 Antigravity 侧栏使用 QuadBody Studio 操控台时：

1. 直接调用本插件提供的 MCP 工具 `quadbody_open`（可不传参数，或传入 `library: "demo" | "live"` 与任务 `id`）以在侧栏打开完整操控台面板。
2. 若本机控制台服务尚未启动，提示用户双击工作副本目录下的 `打开操控台.cmd` 启动本机服务。
3. 侧栏内提供与浏览器一致的完整功能（新建任务、需求解析与首脑初判、确认启动、实时审批、验收返工、任务删除、偏好设置与额度查看）；所有写操作工具仅对侧栏界面按钮可见（`visibility: ["app"]`），对话模型不可越权调用。
