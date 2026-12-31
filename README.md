# QuadBody Mesh & Studio

**一个对话就能调动多个智能体。想看清每一步，也可以全程用控制台。**

QuadBody 是一款轻量的本机多智能体协作工具。简单任务交给一个智能体就行；需要帮手时，再从 Gemini、Codex、Claude 和 DSH 中挑选成员，不必装齐四个。

## 两种用法，选你习惯的那种

**在一个对话里完成。** 让常用的智能体接入协作内核（`mesh.py`）后，直接在当前对话里说：

> Codex，帮我排查这个接口为什么偶尔超时。请 Gemini 独立检查重试逻辑，你汇总两边的发现，给我一份修复建议。

你只跟 Codex 对话，就能收到汇总结果。不用另开 Gemini 窗口，也不用在两边来回复制需求和回复。

**在可视化控制台完成。** 双击 `打开操控台.cmd`，新建任务、选择谁来统筹、分配工作。横向任务树实时展示谁在执行、哪一步在等待。需要审批、返工或验收时，直接在控制台处理。

**轻量在哪？** 控制台只依赖 Python 3.10+ 标准库，前端已打包，无需安装 Node.js 或额外的 Python 包。想先试试，选择「演练」即可，不调用真实模型。正式协作时，只需配置并登录要用的客户端。

---

## 核心特性

1. **去中心化协作内核（`mesh.py`）**
   - 任意智能体两两直连、动态移交主控权；
   - 跨智能体只读检索历史对话与无痕临时追问（结束后物理销毁，不污染原对话）；
   - 文件白名单写隔离、并发 SHA-256 归属校验、回执准入与人工验收分离；
   - 抗客户端版本更新自愈（`self-heal`）。
2. **可视化操控台（`studio/`）**
   - **开箱免装 Node.js**：已内置单文件静态产物（`studio/index.html`、`studio/tree.html`、`studio/plugin/panel.html`），仅需 Python 3.10+ 即可启动；
   - **内置演练库（Demo）**：零模型消耗即可完整体验新建任务、需求解析、首脑初判推荐模型、实时审批卡片、验收返工与任务删除；
   - **唯一首脑 + 参与成员分工**：支持独立设置每个成员的分工、模型与思考强度；
   - **需求解析 + 首脑初判流水线**：可指定「需求解析智能体」先翻译补充需求，再由首脑评估任务轻重并推荐模型/分工，高亮弹窗由用户一键采纳或保持默认；
   - **实时审批与横向任务树**：支持首脑三档审批（`request / assist / full`）与 `AppServerTransport` 实时审批卡片；横向任务树支持鼠标滚轮直接缩放。
3. **Antigravity 完整版侧栏插件（`studio/plugin/`）**
   - 与浏览器共用同一套完整功能界面，实时双向同步；
   - 顶栏支持一键「打开网页」免登录直达浏览器完整操控台；
   - 所有写操作工具采用 `visibility: ["app"]` 隔离，仅侧栏按钮可触发，对话模型不可见也不可调用。

---

## 快速开始（Windows）

### 前置要求
- **Python 3.10+**（仅使用 Python 标准库，无需 `pip install`）
- （可选）若要在本机库实际调用智能体，需提前在本机登录对应的 CLI 客户端（Antigravity `agy` / Codex CLI / DSH CLI）

### 1. 一键启动浏览器操控台
直接双击根目录的：
```bat
打开操控台.cmd
```
或命令行运行：
```powershell
py -3 -X utf8 -B -m studio --open --idle-minutes 30
```
首次打开建议先在顶栏选择 **「演练」** 库，无需配置或消耗额度即可体验全流程。

> **提示（Edge 权限弹窗）**：如果当前打开的 Microsoft Edge 是以管理员权限运行的，普通权限双击 `打开操控台.cmd` 时 Edge 可能会提示权限不一致。选择弹窗中的「是(Y)」或右键 `打开操控台.cmd` 选择「以管理员身份运行」即可。

### 2. 一键安装 Antigravity 侧栏插件（可选）
直接双击根目录的：
```bat
安装反重力侧栏.cmd
```
安装完成后：
1. 在 Antigravity 插件管理中确认 **QuadBody Studio** 已启用；
2. 保持本机操控台运行（`打开操控台.cmd`）；
3. 在 Antigravity 侧栏「+」菜单选择 **QuadBody Studio**，或在聊天中说「打开操控台侧栏」。

### 3. 配置本机真实智能体
- 复制 `config.example.json` 为本机配置（或直接在操控台「偏好设置」页面核对并启用已检测到的本机客户端）；
- 个人配置与任务数据库默认保存在当前用户的本地应用目录（`%LOCALAPPDATA%\QuadBody\Studio`），不会写入项目代码目录。

---

## 二次开发与测试

### 运行自动化单测
```powershell
py -3 -X utf8 -B -m unittest discover -s studio -t .
```

### 重新构建前端（仅修改 `studio/ui/` 或 `task_console/` 源码时需要 Node.js）
```powershell
cd studio\ui
npm install
node build.mjs
```

---

## 目录说明

- `mesh.py` / `mesh_store.py` / `adapters.py` / `context_hub.py` / `policy.py` / `resilience.py`：去中心化协作内核
- `studio/`：本机 HTTP 服务、任务引擎、能力协商、审批中继与前端源码/产物
- `studio/plugin/`：Antigravity MCP App 侧栏插件包（含内置唤起技能）
- `task_console/`：横向任务树 / Git 轨迹 / 事件流视图源码

---

## 许可协议

本项目采用 [MIT License](LICENSE) 开源。
