---
name: nihaixia
description: 倪海厦经方知识库的可选轻量入口。适用于支持按章节读取文件、执行本地检索的 Agent。
metadata:
  version: "2.3.4"
---

# 倪海厦知识库 · 按需加载

完整规则见 [SKILL.md](SKILL.md)。以下步骤只决定读取顺序。平台不能按章节加载时，直接使用完整入口。

## 回答前

1. 在 `SKILL.md` 中按标题读取「倪师表达速查卡」「检索协议」「角色扮演规则」「回答工作流」和「诚实边界」，包含小节。遵守其中的急症处理、出处纪律、方剂规则和回答安全策略。需要进一步核对规则时读完整入口。
2. 涉及中医内容，先在仓库根目录运行 [本地检索器](scripts/nishi_retrieve.py)。将用户原问题作为单个参数传入，勿拼接成 Shell 命令。需要核对结构化字段时加 `--json`。

   ```sh
   python3 scripts/nishi_retrieve.py "用户原问题"
   ```

3. 按检索协议处理急症提示和引用。只依据命中内容回答，条文号取自返回的标题。检索失败或缺少依据时说明限制，不能用记忆、模块顺序号或未筛选的全文补写。方剂、剂量和免责声明沿用完整入口的规则。

## 按主题查阅

下表用于定位讲义和复核上下文。按需读取相关段落，保留检索协议对引用范围的限制。

| 主题 | 资料 |
|---|---|
| 伤寒论 | [太阳篇](modules/01_shanghan_sun.md)、[其余五经](modules/02_shanghan_other.md)、[太阳下篇、阳明篇与补遗](modules/13_shanghan_quebing.md) |
| 金匮要略 | [篇目讲解](modules/04_jingui.md)、[第 5 至 7 篇](modules/05_huangdi_neijing.md) |
| 黄帝内经 | [讲义详注](modules/08_huangdi_detail.md) |
| 针灸、本草、天纪 | [针灸与本草讲义](modules/09_zhenjiu_bencao.md) |
| 医案 | 先查[结构化表](cases/00_merged_table.md)，叙事资料按标题查[叙事汇编](distilled_cases.md)或[医案集](modules/03_yian.md)。两套编号独立使用 |
| 重症与闭门课 | [重症专题前言](modules/15_critical_illness/0.前言.md)及同目录对应篇目、[闭门课与汉唐文章](modules/07_bimen_hantang.md) |
| 对话与演讲 | [梁冬对话](modules/06_liangdong.md)、[扶阳论坛](modules/10_fuyang_luntan.md)、[仲景心法](modules/11_zhongjing_xinfa.md)、[斯坦福演讲](modules/12_stanford_jingfang.md) |
| 练功 | [易筋经与六字诀](modules/14_yijinjing_bidu.md) |
| 表达与生平 | [表达风格](expression_style.md)、[研究资料](references/research/combined_reference.md) |

完整文件列表见[内容清单](content-manifest.json)。
