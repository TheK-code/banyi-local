# 伴译 · Banyi

> 本地离线的「译词伴侣」：打字 / 复制 / 选中中文，任务栏浮窗即显示英文译词与英语音标。
> 不替换输入法、不联网、无需账号，可与微信输入法并存。

只借鉴了「上屏即译」这一产品思路，与任何输入法产品无代码或数据关系。

## 它能做什么

- **三种触发方式**：复制 / 选中中文（剪贴板监听）、实时打字（UIA 轮询 + 低层键盘钩子）。
- **任务栏浮窗**：与任务栏等高重叠显示，自动适配**不同 PC、不同高度的任务栏**（含小任务栏）与 DPI；顶部高光线与任务栏融合。
- **左右分栏 + 2×2 译文块**：左栏原文（窄），右侧译文块网格，块内是**英语拼读音标（IPA）** + 英文释义；内容多时滚轮翻页，右侧细条为滚动位置提示。
- **悬停看全文**：鼠标移到译文块 / 原文 / 收藏夹卡片上，弹出大字体浮窗显示未截断的完整内容。
- **收藏夹**：清单式大卡片，一行一词，左原文、右多个译文小卡片（一个卡片一个译义），窗口缩放自适应。**只有手动点「标记」才会写入，绝不自动收集输入内容**。
- **词典离线**：内置精简 CC-CEDICT；英语 IPA 表可选自建。运行时不发起任何网络请求。
- **热键**：统一使用 `Ctrl+Alt+Shift` 三修饰键，避免抢占常用组合。

## 演示

以下 6 张图由 `banyi_local.py` 的真实 GDI 绘制函数**离屏渲染**生成（非屏幕截图），词条取自离线词典示例，不含任何真实输入内容。文件名序号 `demo-0X`、图注 ①~⑥ 与文章出现顺序三者一致。

**① 完整浮窗**：与任务栏等高重叠，左窄栏放原文，右侧 2×2 译文块，最右是按钮区。

![① 完整浮窗](docs/images/demo-01-strip.png)

**② 局部特写**：每个块内是英语拼读音标（IPA）＋ 英文释义，手机宽度下也可读。

![② 局部特写](docs/images/demo-02-closeup.png)

**③ 悬停全文**：鼠标停在译文块上弹出大字号浮窗，完整释义自动换行，长内容不再被截断。

![③ 悬停全文](docs/images/demo-03-hover.png)

**④ 多义项滚动**：义项超过 4 个时，右缘出现迷你滚动条，滚轮继续翻看。

![④ 多义项滚动](docs/images/demo-04-scroll.png)

**⑤ 任务栏自适应**：同一词条在 48 / 72 / 96px 三档任务栏高度下自动重算布局、字号与按钮位置。

![⑤ 任务栏自适应](docs/images/demo-05-adaptive.png)

**⑥ 收藏夹**：一行一词，左原文，右多个译文小卡片，窗口缩放自适应。

![⑥ 收藏夹](docs/images/demo-06-vocab.png)

## 实现要点

- **实时打字**用 `difflib.SequenceMatcher` 做增量 diff，只取最后一个词典词。早期用「最长公共前缀」判断新增文字，只有文本框末尾打字才准，往中间插入会把后面的旧文字一起当成新内容；改成通用 diff 后插入、整段替换都能正确识别。
- **任务栏融合**按真实客户区尺寸重算布局，顶部 2px 高光线取自任务栏本身左右取色；Win11 不允许第三方窗口真正嵌入，故用置顶等高覆盖做视觉融合。
- **离线与隐私**：运行期零网络请求；日志、收藏夹等本机私有数据默认由 `.gitignore` 排除。公开的是代码，不是输入记录。

## 快速开始

环境：Windows 10/11 + Python 3（64 位）。程序主体只用标准库。

```powershell
# 可选：实时打字监控需要 UIA；不装的话程序会自动降级，其余功能照常
pip install -r requirements.txt

# 前台运行（便于看日志）
python banyi_local.py

# 后台无窗口运行
pythonw.exe banyi_local.py
```

也可双击 `启动.vbs` 后台启动。脚本不写死任何机器路径：默认用 PATH 里的 `pythonw.exe`；
若你的 Python 是便携版，在脚本同目录新建 `python.local.txt`，写入一行 `pythonw.exe`
的绝对路径即可（该文件已被 git 忽略）。

程序启动后浮窗显示约 25 秒会自动收起；打一段中文、复制中文，或按
`Ctrl+Alt+Shift+V` 即可唤回。

## 热键与按钮

| 热键（`Ctrl+Alt+Shift` + …） | 作用 |
| --- | --- |
| `T` | 翻译当前选中内容 |
| `S` | 剪贴板监听开关 |
| `U` | 实时打字监控开关 |
| `L` | 打开收藏夹 |
| `V` | 显隐整个浮窗 |
| `B` | **仅**显隐按钮区（浮窗保持可见） |
| `Q` | 退出程序 |

按钮：`标记`（收藏 / 取消收藏）、`复制`、`收藏夹`、`?`（使用指南）、`─`（收起浮窗）、
`×`（**真正退出**程序，等同热键 `Q`）。

> 注意：`─` 与 `×` 在 2×3 按钮布局中是相邻的两个按钮。只想收起浮窗请点 `─`
> 或用 `Ctrl+Alt+Shift+V`，误点 `×` 会直接退出程序。

## 数据文件与许可

| 文件 | 是否随仓库提供 | 许可 |
| --- | --- | --- |
| `data/cedict.json.gz` | ✅ 内置（clone 即用） | **CC BY-SA 4.0**，源自 CC-CEDICT，见 `NOTICE.md` |
| `data/en_ipa.json.gz` | ❌ 不提供 | 需自行构建，见下 |

**代码是 MIT，词典数据不是。** 详见 `LICENSE` 与 `NOTICE.md`。

### 英语音标（IPA）需自行构建

本仓库**不附带**英语 IPA 数据，因为上游 `open-dict-data/ipa-dict` 的英式数据集
（en_UK，源自 ipacards）是 **GPL-3.0** 衍生，不能随 MIT 项目再分发；而美式 en_US
数据集是 MIT，可以。首次构建需联网下载一次，之后运行期完全离线：

```powershell
python ipa_builder.py          # en_UK 英式 / GPL-3.0，仅限个人本地使用
python ipa_builder.py --us     # en_US 美式 / MIT，可再分发
```

**没有 `data/en_ipa.json.gz` 时程序照常运行**，只是译文块不显示音标注释
（`_load_ipa()` 返回空表），不会报错、不影响译词。

### 重新构建中文词典

```powershell
# 从 https://www.mdbg.net/chinese/dictionary?page=cedict 下载 cedict.zip
# 放到 data/ 目录，然后：
python dict_builder.py
```

原始 `cedict.zip` 不入库，避免重复分发上游数据。生成的 `cedict.json.gz` 内
`source` 字段已保留 CC-CEDICT 署名与许可信息。

## 隐私

`data/` 下的 `app.log`、`vocab.json` 等是**本机私有数据**，默认已被 `.gitignore`
全部排除。日志会记录轮询到的输入文本与窗口信息，收藏夹是你手动标记的词条 ——
**请勿手动提交这些文件**。程序不会把任何输入内容发送到网络。

## 已知限制

- Win11 任务栏不允许第三方窗口真正 `SetParent` 嵌入，因此采用 `HWND_TOPMOST`
  等高覆盖 + 背景色 / 高光线取色来视觉融合，并非系统级嵌入。
- 实时打字依赖 UIA 读取输入框；少数自绘输入框（Canvas 类）读不到，此时可用
  复制 / 选中方式触发。Chromium/Electron 应用（如飞书、WorkBuddy）已做适配。
- 主程序未声明 DPI-aware，悬浮详情窗的收起改用 `WM_MOUSELEAVE` 而非鼠标坐标比较，
  以规避缩放下的坐标系不一致。
- 未加单实例互斥锁：重复启动会争抢热键，请保持一个实例。

## 目录结构

```
banyi-local/
├── banyi_local.py       # 主程序：Win32 窗口、GDI 自绘、钩子、UIA、词典查询
├── dict_builder.py      # 由 CC-CEDICT 生成 cedict.json.gz
├── ipa_builder.py       # 由 IPA Dict 生成 en_ipa.json.gz（可选）
├── 启动.vbs             # 后台启动
├── requirements.txt     # 可选依赖 uiautomation
├── LICENSE              # MIT（仅代码）
├── NOTICE.md            # 第三方数据署名与许可
├── docs/
│   └── images/          # 6 张离屏渲染演示图（①~⑥）
└── data/
    └── cedict.json.gz   # CC BY-SA 4.0
```

## 致谢

- [CC-CEDICT / MDBG](https://www.mdbg.net/chinese/dictionary?page=cedict) — 汉英词典数据（CC BY-SA 4.0）
- [open-dict-data/ipa-dict](https://github.com/open-dict-data/ipa-dict) — 英语 IPA 数据源
- [Python-UIAutomation-for-Windows](https://github.com/yinkaisheng/Python-UIAutomation-for-Windows) — 可选依赖
