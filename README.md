# 墨语 · 长文写作客户端

一个用 **纯 Python（Kivy）** 写的安卓写作 App，操作方式照着 DeepSeek 网页版来：左边对话、右边写作，流式出字、Markdown 排版、思考过程可折叠。目标是能在 **Redmi 14C** 这类千元机上流畅码字。

> 不是网页套壳，也没有服务器；所有会话都存在手机本地，API 直连服务商。

![聊天界面](docs/screenshot-chat.png)

---

## 功能清单

| 需求 | 实现 |
| --- | --- |
| 类似 DeepSeek 网页版的长文创作 | 对话流 + 流式输出 + Markdown 渲染（标题/列表/引用/代码块/表格）+ 思考过程折叠 |
| 思考模式开关 | 底部「思考」胶囊一键开关；关掉时会**显式**下发 `thinking:{"type":"disabled"}`（DeepSeek 默认是开的） |
| 思考强度可选 | 低 / 中 / 高，点「强度」胶囊弹出选择面板；按服务商映射成 `reasoning_effort: low/high/max`、`low/medium/high` 或 `thinking.budget_tokens` |
| 模型选择 | 模型面板可切换、增删；每个服务商自带预设列表 |
| API 入口 | 设置页填 Base URL、API Key、模型名，内置 DeepSeek / 硅基流动 / OpenRouter / 自建 4 个预设 |
| 对话内 token 计算 | 每条消息 `↑输入 ↓输出`、会话状态栏 `上下文 8.4k/131.1k · 6% · 累计 ↑12k ↓4.5k`、输入框实时估算 |
| 导出 .md | 单条对话 / 全部对话导出为 Markdown，也可以整段复制；安卓上直接写到「下载/墨语」 |
| 多任务并行 | 多个对话可以**同时生成**，切走不中断；列表里能看到「生成中 · 停止」，后台跑完会提示 |
| 重命名 | 对话列表里「改名」，或 `…` 菜单「重命名当前对话」；改名后导出文件名跟着变 |
| 附加 | 会话管理、重试、重生成、停止、续写/大纲/扩写/润色/缩写快捷指令、深色浅色主题、中文字体自适应 |

<table>
<tr>
<td><img src="docs/screenshot-effort.png" width="260" alt="思考模式与强度"></td>
<td><img src="docs/screenshot-settings.png" width="260" alt="设置页"></td>
<td><img src="docs/screenshot-chats.png" width="260" alt="并行任务列表"></td>
</tr>
</table>

---

## 一、桌面先跑起来（3 分钟）

需要 Python 3.9+。

```bash
cd moyu
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

启动后点右上角 `…` → 设置 → 填 API Key → 保存。第一次没填 Key 会自动弹出设置页。

桌面窗口默认按手机比例（380×720）打开，方便看真实排版。

---

## 二、装到 Redmi 14C 上

### 方式 A：GitHub Actions 打包（推荐，不用装安卓工具链）

1. 把 `moyu` 目录**整体作为一个仓库**推送到 GitHub（`buildozer.spec` 要在仓库根目录）。
2. 打开仓库的 **Actions → 打包安卓 APK → Run workflow**。
3. 等 15~40 分钟（首次要编译 Python 和依赖，之后的运行会命中缓存）。
4. 在这次的运行记录底部下载 **`moyu-apk`**，解压得到 `moyu-debug.apk`。
5. 传到手机安装（需要允许「安装未知来源应用」）。

> Redmi 14C 是 arm64 机型，`buildozer.spec` 里只打 `arm64-v8a`，安装包更小、编译更快。

### 方式 B：本机 buildozer（Linux / WSL2 / macOS）

buildozer 不能在 Windows 原生环境打包，用 WSL2 或 Linux 机器：

```bash
sudo apt install -y git zip unzip openjdk-17-jdk python3-pip \
  autoconf libtool pkg-config zlib1g-dev libncurses-dev cmake libffi-dev libssl-dev
pip install buildozer "cython<3" virtualenv

cd moyu
buildozer -v android debug          # 产物在 bin/moyu-debug.apk
buildozer android deploy run        # 手机连上后直接装并运行
```

调试看日志：

```bash
buildozer android logcat | grep -i python
```

### 装完第一次用

打开 App → 右上角 `…` → 设置 → 选服务商、填 Key → 点「测试连接」→ 保存。

---

## 三、API 与思考模式怎么对应

DeepSeek 2026 版接口本身就提供「思考开关 + 思考强度」，模型是 `deepseek-flash` / `deepseek-v4-pro`，
上下文 1M。请求长这样（官方文档 [Thinking Mode](https://api-docs.deepseek.com/guides/thinking_mode/)）：

```json
{
  "model": "deepseek-flash",
  "messages": [...],
  "stream": true,
  "stream_options": {"include_usage": true},
  "thinking": {"type": "enabled"},
  "reasoning_effort": "high"
}
```

注意 DeepSeek **默认就是开启思考**的，所以 App 在「关」的时候会显式发 `{"type": "disabled"}`，
否则你以为关掉了、其实还在思考。

不同服务商的实现方式不一样，App 里用**适配方式**这一个概念统一了：

| 预设 | Base URL | 思考模式 | 强度 |
| --- | --- | --- | --- |
| DeepSeek 官方 | `https://api.deepseek.com/v1` | `thinking:{type:enabled/disabled}` + `reasoning_effort` | 低 `low` / 中 `high` / 高 `max` |
| 硅基流动 | `https://api.siliconflow.cn/v1` | `thinking:{type, budget_tokens}` | 低 2048 / 中 8192 / 高 24576 |
| OpenRouter | `https://openrouter.ai/api/v1` | 下发 `reasoning_effort` | low / medium / high |
| 自建 / 其他兼容接口 | 自己填 | 只发 `reasoning_effort` | low / medium / high |

界面上的操作：

- 底部 `思考 开/关` 胶囊：一键开关，关掉后不发 `reasoning_effort`（DeepSeek 会发 `disabled`）。
- 底部 `强度 低/中/高` 胶囊：点开「思考模式」面板，能看到每档**实际会发什么参数**（例如
  `reasoning_effort: max`、`budget_tokens: 2048`），选中的那档会高亮；选强度时会顺手把思考打开。

设置页的「思考模式适配方式」还可以手动指定（自动 / thinking+reasoning_effort / 只发 reasoning_effort / 切模型 / budget_tokens / 不下发），
老服务商只有「思考模型 / 非思考模型」两个模型名的，就选「切模型」。

**容错**：如果某个服务商对某个参数报 `400 Unrecognized request argument`，客户端会自动去掉该参数重试，并在设置里记下来（「已跳过参数」），下次不再发。所以乱填也能跑通。

其他可在设置里改的：上下文窗口（默认 1048576 = 1M）、单次最大输出（**默认 0 = 交给服务端**：
非思考 8K / 思考 64K / `max` 档 128K）、温度（思考模式下 DeepSeek 不生效，App 会自动不发）、系统提示词、额外 JSON 参数。

> 从旧版本升级：`settings.json` 里的 `deepseek-chat` / `deepseek-reasoner` 会自动迁移成 `deepseek-flash`，
> 旧的默认值（上下文 131072、max_tokens 8192）也会换成新接口的（1048576、0＝自动）。

---

## 四、Token 是怎么算的

- **服务端给了就用真的**：请求时带 `stream_options: {include_usage: true}`，DeepSeek 会把 `usage` 附在最后一块上，界面显示 `↑输入 ↓输出`，底部统计就是真实用量。
- **思考 token 单独显示**：DeepSeek 会在 `completion_tokens_details.reasoning_tokens` 里给出思维链消耗，消息底部显示成 `↑18 ↓640 · 思考 512 · 3.2s`，思考块标题也用它。
- **没给就用估算**：界面显示 `≈`。估算在 `app/tokens.py`，按字符类别加权（汉字 ≈0.75 token/字、中文标点 ≈1、英文 ≈1/3.7 字符、数字 ≈1/3 字符），误差大约 ±15%。

为什么不用 `tiktoken`？它没有 Android 平台的轮子，硬塞几十 MB 也不值得——这个 App 只需要「大概多少、上下文还剩多少」。

状态栏含义：

```
上下文 8.4k/1M · 1% · 累计 ↑12.3k ↓4.5k · 思考 3.2k
        └ 最近一次请求占用的上下文   └ 整个对话累计的输入/输出/思考
```

---

## 五、导出 .md

右上角 `…` → 「导出当前对话为 .md」或「导出全部对话」。

安卓上的保存位置（按优先级自动选第一个能写的）：

1. `/storage/emulated/0/Download/墨语/` —— 文件管理器首页一般就能看到
2. `/storage/emulated/0/Android/data/com.moyu.writer/files/exports/`
3. 应用私有目录（一般用不到）

导出的 Markdown 长这样：

```markdown
# 秋日散文：结构与大纲

- 模型：`deepseek-flash`
- 思考模式：开启（高强度）
- 创建时间：2026-12-14 09:21
- Token 统计：输入 186 · 输出 742 · 合计 928

---

## 用户

我想写一篇关于秋天的散文……

## 助手

<details>
<summary>思考过程 · 928 tokens</summary>

先定结构，再写细节……

</details>

正文……
```

不想导文件时，也可以用「复制当前对话（Markdown）」直接拷到剪贴板。

---

## 六、多任务并行 & 重命名

### 并行

多个对话可以同时生成，**切走不收手**：

- 在对话 A 发一条 → 顶部 `+` 新建对话 B → 再发一条：两个任务同时跑，状态栏显示 `并行 2`。
- 对话列表里，正在生成的行会亮起 `生成中 · 停止`，点一下就能停那一个，不影响其他。
- 后台跑完会弹一句「《标题》已生成完成」，不会打断你当前正在写的内容。
- 当前对话在生成时，发送按钮变「停止」；切到别的对话就是正常的「发送」。
- 同时生成的数量有上限（默认 3，设置里可调 1~6）。老手机建议 1~2，内存和网络都更稳。

实现上，每个对话一个 `ChatSession`，由 `TaskManager` 统一管理（`app/tasks.py`），
事件带 `conv_id` 广播，界面只渲染当前会话、其余只记状态。落盘加了锁，多线程写 JSON 不会互相踩。

### 重命名

- 对话列表 → 每行「改名」；
- 或聊天页 `…` → 「重命名当前对话」；
- 回车即保存，名字会用于导出 `.md` 的文件名（非法字符会自动替换）。

新对话的第一条消息仍会自动起名，只有名字还是「新对话」时才会被自动覆盖；
手动改过之后就不会再被自动改掉。

---

## 七、项目结构

```
moyu/
├── main.py                  # 入口：App、窗口、主题、字体
├── buildozer.spec           # 安卓打包配置
├── requirements.txt
├── app/
│   ├── config.py            # 设置项、服务商预设、思考强度映射
│   ├── tokens.py            # token 估算与统计
│   ├── api.py               # OpenAI 兼容客户端（SSE 解析、参数容错、探活）
│   ├── engine.py            # 对话引擎：上下文裁剪、流式事件（不依赖 Kivy）
│   ├── tasks.py             # 并行任务管理：多个会话同时跑、限流、停止
│   ├── store.py             # 会话 JSON 存储
│   ├── exporter.py          # 导出 Markdown
│   ├── md2kivy.py           # Markdown -> Kivy markup（长文分块，避免纹理超限）
│   ├── theme.py             # 深色/浅色配色
│   ├── fonts.py             # 中文字体安装（安卓系统字体 / 自带字体）
│   ├── platform_android.py  # 安卓 Toast、导出目录、状态栏颜色
│   └── ui/
│       ├── widgets.py       # 气泡、思考折叠块、富文本、输入栏、Toast
│       ├── panels.py        # 设置 / 模型 / 对话 / 更多 面板
│       └── root.py          # 主界面，把上面这些串起来
├── assets/                  # 图标、启动图
├── docs/                    # 截图
└── tests/                   # 单元测试 + 本地假服务端集成测试
```

分层原则：`config / tokens / api / engine / tasks / store / exporter / md2kivy` **完全不 import kivy**，所以能在桌面上直接跑测试。

---

## 八、测试

```bash
cd moyu
python -m unittest discover -s tests -v
```

103 个用例，覆盖：

- token 估算、会话统计
- 请求构造（思考开关切模型、三种强度适配、跳过参数、鉴权头）
- 思考参数（DeepSeek 的 `thinking` 开关 + `low/high/max` 映射、关掉时显式 `disabled`、
  思考模式下不发 `temperature`、`max_tokens=0` 不传、老模型名自动迁移）
- SSE 解析（`reasoning_content` / `content` / `usage` / 错误块 / `[DONE]`）
- 对话引擎（流式落库、出错捕获、重生成、上下文裁剪、停止）
- 并行任务（两个会话同时跑、上限拦截、单个停止不影响其他、事件带 conv_id、
  后台落盘归属正确、删除会话时回收）
- 会话存储、Markdown 导出、Markdown 转换
- 重命名落盘
- **本地假 HTTP 服务端**：真实跑一遍流式请求、400 自动去参数重试、401 报错、探活、非流式

---

## 九、已知限制

- **Windows 桌面预览**在 125% 缩放的高分屏上窗口比例会有点歪（Kivy + SDL2 的 DPI 老问题），安卓真机不受影响。
- 单条消息特别长（几万字）时，滚动会略卡；正文会按 900 字符切块渲染，避免单张纹理超过手机 GL 上限。
- 没有图片/多模态输入，没有对话分支（只有重试/重生成）。
- API Key 明文保存在应用私有目录 `settings.json` 里（不 root 拿不到），但没有额外加密。
- 中文依赖系统 CJK 字体；极个别精简 ROM 若显示方框，把一个字体文件放到 `assets/fonts/cjk.ttf` 重新打包即可。
- 强度是否真实生效取决于服务商和模型：DeepSeek 官方只认 `low/high/max` 三档（App 的「中」映射成 `high`，「高」映射成 `max`），面板里会直接写出实际下发的参数；只换模型实现思考的老服务商会显示「强度 —」。

---

## 十、改起来的小提示

- 想加服务商：改 `app/config.py` 的 `PRESETS` 即可（模型列表、Base URL、思考适配方式）。
- 想改系统提示词：App 内设置页直接改，或改 `DEFAULT_SYSTEM_PROMPT`。
- 想改配色：`app/theme.py` 两个字典。
- 想加界面元素：`app/ui/widgets.py` 里的 `Composer` / `MessageRow` 是最常动的地方。

随便改、随便用。
