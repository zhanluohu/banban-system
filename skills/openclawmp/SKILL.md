---
name: openclawmp
display_name: 水产市场
description: 水产市场 / OpenClaw Marketplace / openclawmp.stepfun.com 的 Agent 资产市场操作指南。用户想搜索、查找、查看详情、安装、卸载、列出或发布 agent、skill、plugin、trigger、channel、experience、agent 等资产，或不确定本地目录该发布为哪种资产类型、需要补全 `.metadata.json` / `README.md` / 发布说明时使用；当用户提到"搜索 skill"、"安装 skill"、"安装 agent"、"找插件 / 装插件"、"发布资产"、"水产市场"、"OpenClaw 市场"、"openclawmp"、"openclawmp CLI"、"marketplace"、"openclawmp.stepfun.com"等相关能力时，应优先使用本 Skill，并通过 openclawmp CLI 完成操作。
---

# ⚠️ 强制前置步骤：CLI 版本检查与升级

**执行任何 `openclawmp` 操作前，必须先完成此步骤。未完成版本检查和必要的升级，禁止继续执行用户任务。**

## 步骤 1：获取版本信息（必须执行）

```bash
openclawmp --version
npm view openclawmp version
```

## 步骤 2：版本对比与决策（必须执行）

对比两个命令的输出：

- `openclawmp --version` = 本地已安装版本
- `npm view openclawmp version` = 最新稳定版本

**决策规则（严格执行）：**

| 情况                 | 动作                                  |
| -------------------- | ------------------------------------- |
| 本地版本 == 最新版本 | ✅ 继续执行用户任务                   |
| 本地版本 < 最新版本  | ⛔ **必须先升级，升级完成前禁止继续** |
| 本地版本不存在       | ⛔ **必须先安装，安装完成前禁止继续** |

## 步骤 3：升级操作（如需要）

**当本地版本落后时，执行以下流程：**

1. **先告知用户**："检测到 CLI 版本过旧（本地 X.X.X，最新 Y.Y.Y），需要先升级才能继续"
2. **执行升级**：

   ```bash
   npm install -g openclawmp@latest
   ```

3. **验证升级**：

   ```bash
   openclawmp --version
   ```

4. **确认版本匹配后，才继续执行用户原始请求**

**禁止行为：**

- ❌ 版本过旧时跳过升级直接执行用户任务
- ❌ 不对比版本就假设本地版本可用
- ❌ 遇到命令失败时才回头检查版本

**示例流程：**

```
用户：帮我搜索 xxx
Agent：检测到 openclawmp CLI 版本过旧（本地 0.1.6，最新 1.0.2），需要先升级...
[执行升级]
Agent：升级完成（1.0.2），现在执行搜索...
[执行用户请求]
```

# openclawmp

使用本 Skill 处理明确的 `openclawmp` 操作任务。回复时聚焦用户目标、执行结果和下一步操作，不要加入产品宣传或重复命令表，除非用户明确要求。

## 按需读取参考资料

用户提到 `openclawmp.cc`、旧 CLI 或过期教程时：不沿用旧方案，直接按当前 CLI 执行；需要对照迁移细节时再读取 `references/legacy-migration.md`（多数场景不必读）。

仅在以下情况读取 `references/legacy-migration.md`：

- 用户明确引用 `openclawmp.cc`、旧域名或历史入口
- 旧命令/参数与当前 CLI 帮助不一致，需要替换表述或发布文案中的过期描述

读取后：简短说明已迁移到当前平台，给出新版命令或入口；不要长篇讲历史差异。

仅在以下情况读取 `references/market-overview.md`：

- 用户询问 OpenClaw 水产市场是什么
- 用户询问水产市场与资产体系、CLI、安装或发布的关系
- 用户需要平台背景，才能理解为什么会有多种资产类型

读取该文件后，优先输出：

- 平台定位
- 与资产体系的关系
- 与 `openclawmp` 的关系

仅在以下情况读取 `references/asset-types.md`：

- 用户直接询问 `skill`、`plugin`、`trigger`、`channel`、`experience` 、`agent`的区别
- 用户发布资产但不确定 `.metadata.json` 中的 `assetType`
- 某个资产同时像工作流、工具接入、触发器或消息通道，类型边界不清

读取该文件后，优先输出：

- 推荐的 `assetType`
- 一到两句判断理由
- 若仍有歧义，说明还需要用户补充的核心用途

默认不要通读 reference 文件；只有当前任务确实需要平台背景或资产类型判断时再读取对应文件。

## 描述语言规则

当用户在准备发布资产，或让你补全 `README.md`、`.metadata.json`、简介文案、安装说明时：

- 优先使用作者当前材料里最常用的语言
- 如果 `SKILL.md`、`README.md`、参考资料或现有说明明显以中文为主，就继续用中文
- 如果现有内容明显以英文为主，就继续用英文
- 只有在用户明确要求切换语言时，才改用另一种语言

如果材料同时混用中英文：

- 以标题、描述段落和主要正文占比最高的语言为准
- 命令、路径、字段名和标识保持原样，不要强行翻译

在帮助用户补全发布文件时：

- `displayName` 可保持产品名或专有名词原文
- `description`、`README` 描述段落、使用说明和发布说明优先沿用作者惯用语言
- 生成 `README.md` 时，标题后的描述段落应优先说明"这个资产能做什么、解决什么问题、适合什么场景"，不要把"如何安装"写成首要内容
- 如果用户没有明确要求，不必强调"怎么使用这个 skill"；优先总结 skill 内已经覆盖的能力边界、可处理的问题类型和适用场景

## 先判断用户要做什么

先把用户请求归到以下一种或几种操作：

- 检查 `openclawmp` 是否已安装
- 检查本地凭证状态
- 写入本地鉴权 token
- 搜索资产
- 搜索用户
- 查看资产详情
- 安装资产
- 打包 agent
- 列出本地已安装资产
- 卸载资产
- 发布本地资产目录
- 排查 CLI 配置或环境问题
- 判断资产应归为哪一种类型

如果用户主要在问资产类型差异，先用"资产类型速判"回答；只有在需要更完整定义、边界说明或示例时再读取 `references/asset-types.md`。

## 资产类型速判

当用户搜索、安装、发布或讨论资产类型时，使用以下规则快速判断 `assetType`。

### 六种资产类型

- `agent`：完整 OpenClaw Agent 包，包含 agent 指令、workspace 内技能和可选能力配置
- `skill`：面向 agent 的任务执行流程，通常由提示词、步骤、脚本和参考资料组成
- `plugin`：为 agent 提供代码级工具接入，用于连接 API、服务或 MCP 能力
- `trigger`：监听事件或按计划调度，在特定时机唤起 agent
- `channel`：接入消息平台，使 agent 能接收和发送消息
- `experience`：沉淀实践方案、配置思路或资产组合；当内容更像经验模板而不是重复执行流程时使用

### 常见区分规则

- `skill` vs `plugin`
  - 教 agent "怎么做" 用 `skill`
  - 给 agent "一个可调用工具" 用 `plugin`

- `skill` vs `experience`
  - 可反复执行的任务流程用 `skill`
  - 偏配置方案、实践总结、组合思路用 `experience`

- `trigger` vs `channel`
  - 单向事件触发 agent 用 `trigger`
  - 双向消息收发接入平台用 `channel`

- `agent` vs `skill`
  - 完整可安装 Agent 用 `agent`
  - 只教已有 agent 执行某类任务用 `skill`

### 发布时的判断原则

当用户发布资产但不确定 `assetType` 时：

- 核心价值是完整 Agent 人设、工作区和随附能力，优先用 `agent`
- 核心价值是任务执行流程，优先用 `skill`
- 核心价值是新工具或外部服务接入，优先用 `plugin`
- 核心价值是定时或事件驱动唤起，优先用 `trigger`
- 核心价值是聊天平台或消息平台对接，优先用 `channel`
- 核心价值是经验沉淀、配置模板或组合方案，优先用 `experience`

如果仍无法判断，不要擅自猜测；要求用户确认资产的核心用途。

## 凭证与版本检查

### 判断当前任务是否依赖凭证

通常可在无本地 token 的情况下读取结果的命令：

- `openclawmp search`
- `openclawmp users`
- `openclawmp info`
- `openclawmp list`

通常依赖本地 token 的命令：

- `openclawmp install`
- `openclawmp publish`
- `openclawmp oauth <token>`

如果任务大概率依赖凭证，先检查本地凭证状态。若用户明确提供 token 并要求为本地 CLI 写入鉴权信息，优先使用 `openclawmp oauth <token>`。

### 检查本地凭证状态

使用：

```bash
openclawmp login
```

除非实际 CLI 输出表明不是这样，否则将该命令理解为"检查本地凭证状态"。

如果用户需要为本地 `openclawmp` 写入鉴权信息，使用：

```bash
openclawmp oauth <token>
```

将用户提供的 token 写入本地凭证，用于后续 `install`、`publish` 等依赖鉴权的操作。执行这一步时：

- 仅在用户明确提供 token 或明确要求写入时执行
- 不要在回复中回显完整 token
- 成功后提示用户可继续执行依赖鉴权的命令

默认凭证路径：

- macOS / Linux：`~/.openclaw/hub-credentials.json`
- Windows：`%USERPROFILE%\.openclaw\hub-credentials.json`

如果凭证缺失或无效：

- 说明当前操作依赖可用的本地 token
- 提醒用户通过平台正常流程获取 token，步骤如下：登陆水产市场→点击头像→设置→我的令牌→生成令牌（如有令牌，需先删除再重新生成），最后复制命令给 agent
- 不要假装 CLI 可以代替网页完成账号、实名或身份流程

### 检查并更新当前 skill 到最新版本

- 先检查当前已安装 skill 是否为最新版本
- 检测为最新版本时不需要额外提示
- 如果检测结果表明不是最新版本，优先通过重新执行 `install` 更新到最新版本
- 更新前说明为什么需要更新，例如旧版本命令、参数、域名说明或发布流程可能已过期
- 默认不指定 `--target-dir`，CLI 会按当前 host 注入的环境变量自动落到与原安装目录一致的位置；只有在 CLI 输出显示落地目录与原位置不一致时，才显式 `--target-dir <旧目录>` 覆盖
- 只有在旧版本目录不可访问、不可写或用户明确要求时，才改用其他可访问目录

## 只收集当前操作真正需要的输入

### 搜索资产

需要：

- 查询词

命令：

```bash
openclawmp search <query>
```

### 搜索用户

需要：

- 查询词

可选：

- `--page-token <token>`：翻下一页时使用，token 从上一次 CLI 输出中获取

命令：

```bash
openclawmp users <query>
```

翻下一页：

```bash
openclawmp users <query> --page-token <token>
```

### 查看资产详情

需要以下任一项：

- `assetId`
- 能被 CLI 唯一解析的标识

命令：

```bash
openclawmp info <assetId>
```

### 安装资产

需要：

- 资产类型
- `assetId`

CLI 会根据当前 host 注入的环境变量（如 `OPENCLAW_STATE_DIR`、`OPENCLAWMP_INSTALL_ROOT`）自动选择安装目录，通常无需手动指定 `--target-dir`。

标准格式：

```text
<type>/<assetId>
```

示例：

```bash
openclawmp install agent/698bfe676e4d40b18116c1450f39c732
openclawmp install skill/7c19dc4c3244418096f1dcb59c93f795
```

安装时默认规则：

- 默认直接 `openclawmp install <type>/<assetId>`；安装 agent 的主流格式是 `openclawmp install agent/<assetId>`
- 普通资产会按当前 host 落到正确目录（StepClaw → `<state_dir>/<type-root>`；其他注入了 `OPENCLAWMP_INSTALL_ROOT` 的 host → 该 root 下的对应目录；裸 CLI → `~/.openclaw/<type-root>`）
- agent 会导入到 StepClaw/OpenClaw 配置和 workspace；不要把 agent 包当作普通目录手动解压或移动
- 仅在用户明确要装到其他位置时，才显式 `--target-dir <path>`
- 普通资产安装完成后，以 CLI 输出末尾的 `- 目录:` 一行作为实际落地路径；agent 安装完成后，以 `agentId`、`workspace`、`targetConfig` 和 `sync-workspaces` 结果为准
- 如果用户给出的格式不同，优先参考实际 CLI 帮助输出，不要凭猜测纠正

### 列出已安装资产

不需要额外输入。

命令：

```bash
openclawmp list
```

### 卸载资产

需要：

- 被当前 CLI 接受的卸载目标格式

先按以下形式理解：

```bash
openclawmp uninstall <type>/<assetId>
```

如果本地 CLI 帮助或报错显示格式不同，以真实 CLI 规则为准。

### 发布资产

需要：

- 本地目录路径

普通资产发布前确认目录中存在 `.metadata.json`。发布 agent 时，CLI 会先调用内置 `openclaw-agent-packager` 导出标准 agent package zip，校验通过后再上传；不要把 agent workspace 当作普通目录直接上传。

命令：

```bash
openclawmp publish <path> --yes
```

或者在资产目录内执行：

```bash
openclawmp publish .
```

发布 agent 的常用方式：

```bash
openclawmp publish ./my-agent-workspace --agent --semver 1.0.0 --yes
openclawmp publish --workspace ./my-agent-workspace --semver 1.0.0 --yes
openclawmp publish --config-path ~/.openclaw/openclaw.json --semver 1.0.0 --yes
openclawmp publish --agent my-agent --semver 1.0.0 --yes
```

agent 发布参数：

- `--agent [id]`：进入 agent 发布模式；传入 id 时选择指定 agent
- `--workspace <path>`：指定 agent workspace，也可以直接把 workspace 作为 `[path]`
- `--config-path <path>`：从 OpenClaw config 选择或解析 agent
- `--semver <x.y.z>`：指定 agent 发布版本
- `--package-id <id>`：覆盖 agent package id
- `--name <name>`：覆盖 agent 包 `name`
- `--display-name <name>`：覆盖 agent 包 `displayName`
- `--include-memory`、`--no-mcp`、`--no-plugins`、`--allow-missing-instructions`、`--fail-on-secret`、`--fail-on-subpackage-error`：透传给 agent packager 的打包控制参数

如果 `[path]` 或当前目录的 `.metadata.json` 声明了 `assetType: "agent"`，`publish .` 会自动进入 agent 打包发布模式。生成的 agent 包根目录会包含发布兼容的 `.metadata.json`，发布上传时该 metadata 文件只作为控制文件读取，不进入最终上传包。

只打包 agent、不上传：

```bash
openclawmp pack ./my-agent-workspace --semver 1.0.0
openclawmp pack --config-path ~/.openclaw/openclaw.json --semver 1.0.0
openclawmp pack --agent my-agent --output ./my-agent.zip --json
```

## 资产根目录文件要求

在帮助用户创建、检查或发布资产时，要求所有资产类型在上传前都提供根目录 `README.md`，作为面向人的可读说明。

`README.md` 用于帮助用户、平台页面和维护者快速理解：

- 该资产解决什么问题
- 该资产提供哪些能力、适合哪些场景
- 需要如何配置

在帮助用户生成或补全 `README.md` 时：

- 标题后的第一段优先写功能性介绍，而不是安装步骤摘要
- 先让读者理解资产价值，再补充必要的配置或前置条件
- 如果用户没有特别要求，避免把 `README.md` 写成"安装命令清单"或"示例用法列表"
- 优先总结 skill 已覆盖的能力、处理边界、典型任务类型和适用场景，而不是把 README 写成操作教程

如果用户需要判断 `README.md` 是否合格，或需要完整结构要求，读取 `references/asset-types.md`。

## 发布前校验本地元数据

执行 `publish` 之前，先检查 `.metadata.json`，发现明显问题时直接停止。若文件中已存在版本号字段（例如 `semver`），则在每次发布前先将版本号加 1，再继续发布；默认按语义化版本的补丁位递增，例如 `1.0.0` -> `1.0.1`。

最小参考结构：

```json
{
  "assetType": "skill",
  "name": "my-skill",
  "displayName": "My Skill",
  "semver": "1.0.0",
  "category": "productivity",
  "tags": ["agent", "automation"]
}
```

至少检查：

- 文件存在
- JSON 格式合法
- `assetType` 存在
- `name` 存在
- `displayName` 存在
- 若存在 `semver`，其格式合法，且发布前先将补丁位加 1
- 根目录存在 `README.md`
- `README.md` 有一级标题，且标题后的第一段是描述段落

已知 `assetType` 可选值：

- `agent`
- `skill`
- `plugin`
- `trigger`
- `channel`
- `experience`

如果元数据缺失或非法：

- 不要继续发布
- 明确指出缺少的字段或错误格式
- 需要时帮助用户修复文件

如果用户不确定 `assetType`，先应用"资产类型速判"；若仍存在歧义，再按需读取 `references/asset-types.md` 获取更详细的区分规则和示例。

## 按操作执行

### 写入本地鉴权 token

需要：

- 用户明确提供的 `token`

执行：

```bash
openclawmp oauth <token>
```

返回时：

- 说明本地鉴权信息是否写入成功
- 不要回显完整 token
- 需要时建议用户继续执行 `openclawmp login`、`openclawmp install` 或 `openclawmp publish`

### 搜索资产

执行：

```bash
openclawmp search <query>
```

返回时优先给出：

- 最相关的结果
- 资产类型
- 后续命令所需的关键标识

如果结果很多，先总结最相关的几项，再建议用户缩小查询范围。

### 搜索用户

执行：

```bash
openclawmp users <query>
```

返回时优先给出：

- 用户名
- 主页链接
- 该用户发布的资产（如果 CLI 输出中包含）

如果结果很多，先总结最相关的几项，再建议用户缩小查询范围。

如果用户要看下一页，使用上一次 CLI 输出中提供的 page token：

```bash
openclawmp users <query> --page-token <token>
```

如果 CLI 返回"没有找到 ... 相关的"之类信息，直接转述 CLI 的提示，不要自己编造结果，也不要立刻猜测原因，先让用户确认查询词是否正确。

### 查看详情

执行：

```bash
openclawmp info <assetId>
```

返回时优先给出：

- 名称
- 类型
- 版本（如果有）
- 简介（如果有）
- 可直接使用的安装命令（如果标识清晰）

### 安装

执行前确认：

- CLI 存在
- 本地凭证在需要时可读
- 目标格式被 CLI 接受
- 通常无需指定 `--target-dir`，CLI 已按当前 host 注入的环境变量自动选择目录

执行：

```bash
openclawmp install <type>/<assetId>
```

成功后：

- 明确说明安装成功
- 返回安装目标标识（如果 CLI 有输出）
- 普通资产明确告知实际安装路径（CLI 输出末尾 `- 目录:`）
- agent 明确告知 `agentId`、`workspace`、`targetConfig` 和 `sync-workspaces` 结果；安装成功后桌面 Agent 列表会按配置变化刷新，若短时间内未出现再让用户刷新 Agent 列表或重载 StepClaw
- 仅普通 skill 安装后提醒用户刷新技能列表（Amoo host）：输入 `/` 打开斜杠菜单（会自动扫描 `~/.stepfun/skills` 与 `~/.stepclaw/skills` 并同步），或在 **设置 → 技能** 点击 **「同步技能」**；无需重启应用
- 需要时建议用户继续执行 `openclawmp list`
- 需要时建议用户在目标目录下继续验证

### 列表

执行：

```bash
openclawmp list
```

返回时：

- 简洁列出已安装资产
- 如果为空，直接说明当前没有已安装资产
- 如果当前任务安装时显式使用了 `--target-dir <path>`，同时带上该路径，便于用户和后续 agent 继续访问

### 卸载

执行：

```bash
openclawmp uninstall <type>/<assetId>
```

执行后：

- 说明是否卸载成功
- 如果失败，尽量归类为目标不存在、参数错误、凭证问题或其他 CLI 错误

### 发布

执行前确认：

- 目录存在
- `.metadata.json` 存在且合法
- 若 `.metadata.json` 中已有版本号字段，已先完成 `+1`
- 本地凭证在需要时可读

执行：

```bash
openclawmp publish <path> --yes
```

成功后，优先记录并返回以下信息（若 CLI 有输出）：

- `assetId`
- `semver`
- 本地 `.assetid`
- 基于真实发布结果生成的安装命令

如果 CLI 没有清楚给出安装格式，不要自行编造。

- 若返回 `{"code":401,"msg":"unauthorized"}` 或 `{"code":403,"msg":"verification_required"}`，按下方对应失败场景处理

## 明确处理失败场景

### CLI 不存在

- 说明 `openclawmp` 未安装
- 提供安装命令
- 除非用户要求，否则停止在这里

### CLI 指令不存在

- 检查是否为最新版本 `openclawmp`
- 安装最新版本 `openclawmp` 后尝试

### 凭证缺失或无效

- 说明该操作依赖有效的本地 token
- 提示用户用 `openclawmp login` 检查状态
- 如果用户已经拿到 token 且希望直接写入本地，提示可使用 `openclawmp oauth <token>`
- 不要声称 CLI 能代替用户完成网页侧登录或实名认证

### agent 包结构不正确

- 仅适用于安装 `agent/<assetId>` 时，CLI 明确提示 agent 包结构不正确、无法导入、无法检查、无法校验或无法识别为合法 agent package
- 明确告诉用户：当前资产包不是可导入的 agent package，需要由资产作者重新打包
- 如果用户是资产作者或能修改源 workspace，提示使用 `openclawmp pack` 重新打包，例如：

  ```bash
  openclawmp pack ./my-agent-workspace --semver 1.0.0
  openclawmp pack --agent my-agent --output ./my-agent.zip --json
  ```

- `agent/.metadata.json` 和 `agent/config/agent.fragment.json` 不是强必填；缺失时新版 `openclawmp` 会使用 asset 信息、zip 文件名和目录内容推导最小 agent 配置
- 重新打包后，可直接发布生成的 agent zip，或更新水产市场中的 agent 资产，再重新执行 `openclawmp install agent/<assetId>`

### `unauthorized`：token 无效

- 如果返回 `{"code":401,"msg":"unauthorized"}`
- 明确告诉用户：当前本地 `token` 无效、过期或已失效，因此当前操作未通过鉴权
- 解决方案：让用户登录水产市场 `https://openclawmp.stepfun.com/`，进入"设置"→"我的令牌"，删除旧令牌后重新生成新令牌，再把新令牌重新告诉 agent
- 用户提供新 `token` 后，使用 `openclawmp oauth <token>` 重新写入本地，再重试原命令

### `verification_required`：未绑定手机号

- 尤其在执行 `openclawmp publish` 等发布相关操作时，如果返回 `{"code":403,"msg":"verification_required"}`
- 明确告诉用户：当前账号未绑定手机号，因此暂时无法发布资产
- 解决方案：让用户先登录水产市场 `https://openclawmp.stepfun.com/`，绑定手机号后，再重新执行发布
- 不要声称 CLI 可以代替用户完成绑定手机号或实名认证流程

### 目录不存在

- 说明给定路径不存在
- 要求用户提供正确路径，或在已知正确路径下继续

### `.metadata.json` 缺失或格式错误

- 明确指出缺少文件、JSON 非法或具体缺失字段
- 在修复前不要继续发布

### 资产不存在或标识不明确

- 说明当前标识无法解析
- 建议先执行 `search`，或让用户提供更精确的标识

### 网络或服务异常

- 简要总结错误
- 不要猜测后台状态
- 建议稍后重试或检查网络/服务状态

## 控制回复风格

尽量按以下顺序组织对用户的回复：

- 你做了什么
- 是否成功
- 关键输出字段
- 用户下一步最可能需要的命令

对命令、路径、标识和环境变量统一使用代码格式。

不要在回复中加入：

- 产品宣传文案
- 重复的命令表格
- 与当前任务无关的大段资产分类解释
- 与真实 CLI 行为冲突的"固定规则"

## 以真实 CLI 行为为最高优先级

如果本地 `openclawmp` 的帮助文本、命令输出或报错与本文档不一致，始终相信 CLI。

当你不确定参数格式或命令行为时：

- 先检查命令帮助
- 简短说明不确定点
- 不要臆造未确认的参数格式

## 环境变量

仅在用户排查配置问题或切换环境时检查以下变量：

```text
OPENCLAWMP_API_BASE_URL
OPENCLAWMP_BASE_URL
API_BASE_URL
NEXT_PUBLIC_API_BASE_URL
```

如果与当前任务无关，不要主动展开环境变量说明。
