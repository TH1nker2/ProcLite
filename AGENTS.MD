# AGENTS.md

本文件是项目根目录的 AI 引导文件，用于让 AI 在开始工作前加载用户的个人档案库（Personal AI Profile），建立对用户背景、偏好、工作习惯与技术能力的会话记忆。
## 个人档案位置

- 项目根目录下应有一个 `.ai-profile/` 文件夹，内含 `AI_START_HERE.md`（统一入口）。
- 档案库远程地址：`https://github.com/TH1nker2/Personal-AI-Profile.git`（私有仓库）。

## 开始工作前（必须按顺序执行）

1. **检查本地档案**：确认项目根目录下存在 `.ai-profile/AI_START_HERE.md`。
   - 存在：先执行一次 `git -C .ai-profile pull` 拉取最新版本（失败可忽略并继续），然后跳到第 3 步。
   - 不存在：执行第 2 步。
2. **从远程拉取档案**：

   ```bash
   git clone https://github.com/TH1nker2/Personal-AI-Profile.git .ai-profile
   ```

   - 若因无凭据或网络受限而失败：暂停并请用户提供访问凭据、由用户手动克隆到 `.ai-profile/`，或把 `AI_START_HERE.md` 等必要文件手动放入 `.ai-profile/`。
   - 克隆成功后，在项目 `.gitignore` 中追加一行 `.ai-profile/`，防止个人档案被提交进本项目仓库。
   - 未成功获取档案前，不得开始正式开发工作。
3. **读取并初始化**：完整阅读 `.ai-profile/AI_START_HERE.md`，按其初始化流程与按需加载规则读取档案：至少阅读 `profile/basic-info.md`、`profile/communication-style.md`、`profile/work-style.md`，再按本任务读取 `skills/`、`projects/`、`experiences/`、`decisions/` 中的相关内容。
4. **输出验收清单**（见 `AI_START_HERE.md` 第 9 节）：
   - 已读取的档案文件清单；
   - 对用户的理解总结；
   - 标记为「待补充」或「AI 推断」的信息；
   - 针对当前任务还需补充的信息。

   等待用户确认后再开始正式工作。

## 工作期间

- 遵守档案中的沟通与工作偏好：回复详细、语气正式；长任务主动同步进度；不确定的信息直接询问；遵循命名规范与语义化版本管理（SemVer）。
- 仅把 `source: user_confirmed` 的内容当事实；「AI 推断、待确认」的内容不得当事实使用。
- 未经用户确认，不得创建、修改、删除 `.ai-profile/` 内任何文件；不得将档案内容外传。

## 工作结束后

- 按 `.ai-profile/AI_START_HERE.md` 第 6 节的记忆沉淀流程，向用户提交记忆更新提案（含 Diff），经用户确认后才写入档案库。

## 说明

- 本文件只负责引导 AI 加载个人档案，具体规范一律以 `.ai-profile/AI_START_HERE.md` 为准。
- 若使用的 agent 只识别 `AGENT.md` 文件名，将本文件重命名为 `AGENT.md` 即可。
