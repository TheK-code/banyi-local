# 第三方数据与授权声明 / Third-party notices

本仓库的**代码**采用 MIT 许可证（见 `LICENSE`）。
仓库内的**词典数据不适用 MIT**，请按下表分别遵守。

## 1. `data/cedict.json.gz` — CC BY-SA 4.0（随仓库发布）

| 项 | 内容 |
| --- | --- |
| 来源 | CC-CEDICT，MDBG：https://www.mdbg.net/chinese/dictionary?page=cedict |
| 上游许可 | Creative Commons Attribution-ShareAlike 4.0 International（CC BY-SA 4.0） https://creativecommons.org/licenses/by-sa/4.0/ |
| 本项目改动 | 由 `dict_builder.py` 解析 `cedict_ts.u8`，过滤词长、去重义项、精简词性标签、建立繁简别名，压缩为 JSON + gzip |
| 署名 | "CC-CEDICT 2026-11-23, CC BY-SA 4.0, https://www.mdbg.net"（已写入数据文件 `source` 字段与主程序文件头） |

该文件作为 CC-CEDICT 的**改编材料**，其本身及任何再改编须继续以
**CC BY-SA 4.0** 提供，并保留上述署名、许可链接与改动说明。
MIT 代码与 CC BY-SA 数据是相互独立的聚合关系：代码的 MIT 授权不因数据而改变，
数据的 ShareAlike 义务也不延伸至调用它的代码。

原始上游包 `data/cedict.zip` **不在仓库内**。如需重新构建，请自行从 MDBG 下载
并放到 `data/`，再运行 `python dict_builder.py`。

## 2. `data/en_ipa.json.gz` — 不随仓库发布

英语 IPA 表由 `ipa_builder.py` 生成，但**生成结果不包含在本仓库中**，原因是上游
`open-dict-data/ipa-dict` 的 Credits / License 章节明确说明：仓库整体为 MIT，但
第三方数据集保留各自原有许可。

| 数据集 | 上游来源 | 许可 | 能否随 MIT 项目再分发 |
| --- | --- | --- | --- |
| `en_UK`（英式） | ipacards by @leoboiko | **GPL-3.0** | 否，仅限个人本地使用 |
| `en_US`（美式） | cmudict-ipa by @lingz，重音标记借助 syllabify by @kylebgorman | **MIT** | 可以 |

因此：

- 个人本地使用英式音标：`python ipa_builder.py`（默认 en_UK）。
- 需要再分发：改用 `python ipa_builder.py --us`（en_US，MIT），并自行复核上游条款。
- 上游仓库：https://github.com/open-dict-data/ipa-dict

`banyi_local.py` 的 `_load_ipa()` 在该文件缺失时返回空字典，程序照常运行，
仅译文块不显示音标注释。

## 3. 运行时可选依赖

`uiautomation`（Python-UIAutomation-for-Windows）通过 `pip install -r requirements.txt`
单独安装，**不随本仓库分发**，其许可以其上游仓库为准。缺失时实时打字监控自动降级关闭，
复制 / 选中翻译等其余功能不受影响。

## 4. 名称说明

「青简」「微信输入法」「飞书」「WorkBuddy」等名称仅用于说明设计思路与兼容性，
与相应权利人无关联，不构成背书。
