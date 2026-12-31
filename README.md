# QuadBody Mesh & Studio

**轻量的本机多智能体协作工具。只需在一个对话里就能调动多个本地智能体，也可以全程使用可视化控制台。按需组合，简单上手。**

- **不用来回复制消息。** 接入协作内核（`mesh.py`）后，在常用智能体的对话里布置任务、确认分工，等它把结果汇总给你。
- **不用敲命令。** 双击 `打开操控台.cmd`，就能在控制台创建任务、查看进度、验收结果。
- **不用装齐四个智能体。** 一个也能用。需要帮手时，再从 Gemini、Codex、Claude 和 DSH 中按需选择。

控制台只需 Python 3.10+，不用装 Node.js 或第三方 Python 包。选「演练」就能先试一遍，不调用模型。正式使用时，只需配置并登录参与任务的客户端。

### 例如：只和 Gemini 对话，三方一起做发布检查

> **你**：请 Claude 统筹审查，Codex 修复问题并补测试。你帮我协调，最后告诉我能不能发布。
>
> **Gemini**：Claude 建议先并行审查和修复，再由它复核关键改动。我负责汇总测试结果和发布建议。按推荐方案开始吗？
>
> **你**：可以，开始吧。

<details>
<summary>展开看完整示例：Gemini 如何在原对话里列出分工、推荐模型并请你确认</summary>

**你在 Gemini 里说：**

> 这个版本准备发布了。请 Claude 统筹审查，Codex 修复已确认的问题并补测试。你帮我协调，最后告诉我能不能发布。

**Gemini 在同一个对话里回复：**

> 本次由 **3 个智能体协作**：Gemini、Claude、Codex。**Claude 负责统筹**，我负责派单和汇总。
>
> Claude 初步评估：任务 **较重**。审查和修复可以并行，但修复完成后还要复核关键改动。建议这样安排：
>
> - **Gemini（我）｜协调与汇总**：整理待查清单，合并审查意见和测试结果。思考强度从 `medium` 调到 **`high`**，重点核对双方结论是否一致。
> - **Claude｜统筹与独立审查**：先查遗漏的高风险文件，再复核修复结果。建议从 `Opus · medium` 换到 **`Sonnet · high`**，把额度集中用在关键改动上。
> - **Codex｜修复与测试**：修复并发冲突和文件误删问题，补回归测试。思考强度从 `medium` 调到 **`high`**，重点检查异常情况下的行为。
>
> **按哪种方案开始？**
>
> 1. **同意推荐方案**：按上面的模型和思考强度执行。
> 2. **保持全部默认**：沿用各成员当前配置。
> 3. **自定义调整**：告诉我想改谁的模型或思考强度。

**你直接回复：**

> 选 3。Claude 保留 Opus 中档，只复核关键改动。其他按推荐来。

确认后，Gemini 按分工派单。审查发现、测试结果和发布建议都会汇总到这个对话里。你不用再开两个聊天窗口，也不用手动转发上下文。

</details>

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

### Claude Code

在 **本机 → 偏好设置 → Claude → 调用入口** 选择并保存，不必手动编辑配置：

- **自动检测**：启动时检测两个入口。都可用时优先沿用内核配置（出厂为 Antigravity）。检测到程序不代表已登录。
- **Claude Code（原生）**：使用本机已登录的 Claude Code CLI，不依赖 Antigravity。
- **Antigravity**：使用已有 `agy` 客户端。选中的入口未安装时不能启用，不会自动换账号重试。

切换后核对模型、思考强度和启用状态。控制台的选择仅存于本机偏好，不改写命令行配置；新安装客户端后重启控制台。原生驱动已用真实 CLI 和本地模拟模型服务测试，未验证在线推理。

<details>
<summary>命令行用户：手动指定 Claude Code 或自定义安装路径</summary>

在根目录复制 `config.example.json` 为 `config.json`（已有则沿用），只替换 `agents.claude` 的值：

```json
{
  "enabled": true,
  "driver": "claude-code",
  "binary": "",
  "default_model": "sonnet",
  "available_models": ["sonnet", "opus"],
  "default_effort": "medium",
  "available_efforts": ["low", "medium", "high"],
  "capabilities": ["aesthetic", "ui_design"]
}
```

`binary` 留空从 PATH 或用户的 `.local/bin` 查找，也可填写绝对路径（Windows 使用原生 `claude.exe`）。重启控制台，在偏好设置中核对模型，先用只读任务验证。实际调用可能消耗额度。

</details>

原生入口要求 Claude Code **2.1.248 或更新版本**（本地测试版本 2.1.352）。为避免项目配置影响执行，调用时使用 [受限模式](https://code.claude.com/docs/en/cli-reference)，不加载普通用户或项目设置；仅在用户设置中配置的自定义网关可能不可用。

这是 CLI 接入，不是桌面自动化。支持独立只读和指定文件编辑，不开放终端、MCP、完全访问或运行中审批转交。文件范围由任务提示和执行前后快照核查，并非系统级写入隔离。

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
