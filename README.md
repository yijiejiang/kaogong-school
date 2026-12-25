# 考公私塾

<img src="docs/images/banner.png" alt="考公私塾 · 多智能体考公私人辅导系统" width="100%">

自己做的一个考公学习系统。资料、题库、知识、技能、出卷、改卷、学情都放在一个对话框里，数据默认存在本机。

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white)
![Next.js](https://img.shields.io/badge/Next.js-15-000000?logo=nextdotjs&logoColor=white)
![SwiftUI](https://img.shields.io/badge/SwiftUI-iOS%2017-F05138?logo=swift&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-2F5D50)

> [图文版功能使用说明（配界面截图）](https://yijiejiang.github.io/kaogong-school/)

---

## 1. 界面预览

真实页面截图，点击图片可查看原图。

### 1.1 Web 端

<table>
  <tr>
    <td width="50%" align="center">
      <a href="docs/images/showcase/web-library.webp"><img src="docs/images/showcase/web-library.webp" alt="Web 资料库：上传题本并自动识别套卷" width="100%"></a>
      <sub><strong>资料库</strong> · 上传题本套卷，自动识别套卷与原文答案</sub>
    </td>
    <td width="50%" align="center">
      <a href="docs/images/showcase/web-chat.webp"><img src="docs/images/showcase/web-chat.webp" alt="Web 对话：辅导员引用真实作答数据看学情" width="100%"></a>
      <sub><strong>对话</strong> · 辅导员引用真实作答数据看学情</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <a href="docs/images/showcase/web-questions.webp"><img src="docs/images/showcase/web-questions.webp" alt="Web 题库：待复核、题图查看与标签筛选" width="100%"></a>
      <sub><strong>题库</strong> · 待复核题目、原题图与标签筛选</sub>
    </td>
    <td width="50%" align="center">
      <a href="docs/images/showcase/web-skills.webp"><img src="docs/images/showcase/web-skills.webp" alt="Web 技能地图：按模块查看掌握度与来源" width="100%"></a>
      <sub><strong>技能地图</strong> · 按模块看熟练度、薄弱项与技能来源</sub>
    </td>
  </tr>
</table>

### 1.2 iPad 端

<table>
  <tr>
    <td width="50%" align="center">
      <a href="docs/images/showcase/ipad-chat.jpg"><img src="docs/images/showcase/ipad-chat.jpg" alt="iPad 对话：原生 SwiftUI 对话与快捷提问" width="100%"></a>
      <sub><strong>对话</strong> · 原生 SwiftUI 对话与快捷提问</sub>
    </td>
    <td width="50%" align="center">
      <a href="docs/images/showcase/ipad-exam.jpg"><img src="docs/images/showcase/ipad-exam.jpg" alt="iPad 原卷作答：PDF 原卷标注与分题草稿纸" width="100%"></a>
      <sub><strong>原卷作答</strong> · PDF 原卷标注与分题草稿纸</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <a href="docs/images/showcase/ipad-study-period.jpg"><img src="docs/images/showcase/ipad-study-period.jpg" alt="iPad 阶段学情：周期对比、正确率与薄弱点" width="100%"></a>
      <sub><strong>阶段学情</strong> · 周期对比、正确率与薄弱点</sub>
    </td>
    <td width="50%" align="center">
      <a href="docs/images/showcase/ipad-report.jpg"><img src="docs/images/showcase/ipad-report.jpg" alt="iPad 批改报告：逐题对错、解析与原卷定位" width="100%"></a>
      <sub><strong>批改报告</strong> · 逐题对错、解析与原卷定位</sub>
    </td>
  </tr>
</table>

---

## 2. 为什么做这个

备考的时候，资料散在 PDF、网课视频、公众号文章和几个网盘里。真正做题时想回头找一个公式，通常要翻很久。市面上的题库和 AI 助手大多不能吃我自己的资料，也没法按我的薄弱点出题。

所以就有了这个项目：把资料丢进去，让它变成能检索、能引用、能出题、能批改的东西。

现在它大概能做完这些事：

- 上传讲义、网页、截图、录音或者 B 站课程，自动解析成可检索的知识
- 资料里带题目的话自动切进题库，按「牛吃草」这种细粒度标签打标，出卷时按标签选题
- 从资料里抽出「这个知识点怎么考、题目长什么样、步骤是什么、坑在哪、还会怎么变」
- 按模块组卷，或在原 PDF 上看题、用电子答题卡作答。交卷后判分并更新掌握度，错题可按需生成解析
- 回答上方有可展开的「执行过程」，能看转接和工具调用（联网搜索、查技能、组卷等），跑完自动收起
- 左侧对话可以置顶、归档和重命名，归档的收在底部；继续聊已归档的会话会自动放回最近对话
- 对话里可以引用整条回答或选中片段继续追问：引用会随问题交给老师作为上下文，发送后的消息保留引用卡片，点击能跳回原消息
- 网页功能页右下角可打开聊天小窗，接着聊同一个会话，复杂问题可手动交给 DeepSeek Harness
- 用技能地图看每个板块练到什么程度，按薄弱点排周计划
- 在 Web 和 iPad 查看阶段学情，比较两个等长周期，并在后台生成可追溯的阶段报告
- 拍纸质试卷批改：多模态模型识别题目和手写作答，复核后入库、同步学情
- 每个知识单元都有一套全屏演示：公式、表格、流程图、图表和示意图随知识一起保存，点开即播
- 记录每个模型和服务商的调用量与费用

---

## 3. 功能更新

按时间倒序，记录主要功能和工程变化。更细的提交记录见 [git log](https://github.com/yijiejiang/kaogong-school/commits/master)。

| 日期 | 更新 |
|---|---|
| 2026-12-25 | iOS 对齐 Web 能力并优化 iPad 单题版面：资料库支持多文件上传、存资料/抽题目用途、PDF 识别模式与 OCR 服务，题本可后补答案，详情支持逐页覆盖、单页复识、重试待处理页、重传/重匹配答案；题库支持手动裁剪题图与查看解析；知识挖掘支持异步批量抽取进度、按资料筛选、收藏搜索、恢复待审并补全详情字段；学情看板新增模块雷达、14 天得分率、知识点热力图、预警/倒计时与一键生成周计划；费用页展示每日费用、最近调用和 OpenCode Go 价目；设置页新增单助手试点开关、模型连通性测试、供应商预设与功能模型一览；对话支持复制整条消息，通知可跳转报告，纸质批改复核可编辑题型、模块、选项和评分点；修复批量知识抽取与周报模型解析。iPad 非 PDF 单题题卡改为竖向居中并带轻阴影，单题作答隐藏上一题/下一题栏 |
| 2026-12-20 | 对话引用升级：支持引用整条回答或选中片段追问，输入区显示引用卡片并可取消；发送后的消息保留引用样式，点击引用可跳回来源消息。Web 支持选中片段引用，Web 与 iOS 均支持整条引用、引用卡片和来源跳转；后端以结构化 `quote` 字段把来源与摘录注入 ADK 和 DeepSeek Harness 上下文，旧会话保持兼容 |
| 2026-12-18 | iPad 题图支持放大涂写：点击答题栏放大按钮或题图进入可双指缩放 / 拖动的放大页，直接用 Apple Pencil 在 1×–5× 缩放的题图上书写、擦除；笔迹自动换算并同步回题面涂写 |
| 2026-12-18 | 费用页新增「按角色」统计并展示 DSH 独立渠道：DeepSeek Harness 对话/阶段报告的 token 用量和费用按「DeepSeek Harness」角色与实际渠道计入，OpenCode Go 订阅按包月处理 |
| 2026-12-18 | 设置页模型接入新增 DeepSeek Harness（DSH）独立 LLM 配置：可单独设置 Base URL / API Key / 模型并测试连通性；支持 OpenCode Go 订阅模型（自动走 OpenAI 兼容网关并附带 x-opencode-session 请求头；Key 可单独填写或沿用全局 OpenCode Go Key），留空 Base URL 沿用 DeepSeek 官方配置 |
| 2026-12-18 | 聊天输入框支持 @资料：输入 @ 或点「@资料」选择一份或多份资料，助手回答时会按问题检索被 @ 资料的相关片段，需要时再读取原页、套卷或资料状态，并注明资料名和页码；Web 与 iPad 同步 |
| 2026-12-17 | 原有单助手/资料整理/资料搜集 agent 共用业务工具，可直接诊断并修复资料入库、OCR/套卷答案和题库待复核问题，聊天页会携带当前选中的资料/考试上下文；DeepSeek Harness 实时展示思考过程与工具调用，支持套卷答案核对和题库待复核题复核（查答案表、批量通过、重裁题图、重验套卷）；iPad 新建套卷改为先选资料再选套卷 |
| 2026-12-13 | 学情支持近 7 天、近 30 天和自定义范围对比，阶段报告可后台生成并在中断后续跑。原卷错题解析可复用已核对的题干与材料。新增单助手试点，Web 与 iOS 的 Markdown 支持 LaTeX 公式 |
| 2026-12-11 | 题库保留跨页材料与原页，缺条件、图表或答案的题进入待复核。套卷支持原 PDF 作答与电子判分，新增暂停计时、错题集和按需解析。iPad 支持专注答题与 Apple Pencil 原卷批注 |
| 2026-12-03 | 新增[图文版功能使用说明](https://yijiejiang.github.io/kaogong-school/)，配 12 张界面截图；技能地图支持编辑、删除和移动板块，技能卡标注具体技能包名并可按来源筛选；自定义 Git 仓库导入可命名来源 |
| 2026-12-03 | 修复题库缺少指定题型时跨模块凑数的问题：图推等题型不足会明确提示，不会混入资料分析题，可直接改用 AI 网上选题 |
| 2026-12-03 | AI 网上选题改为只从联网检索结果中摘录题干、选项和答案齐全的真实题目，不再自行编题；检索不到时明确提示，不用其他题凑数 |
| 2026-12-03 | 图形推理等图片型 PDF 支持多模态识别题目：文字层抽不到题时逐页识图，题干、选项、答案和原题图一起入库，答案优先从资料答案表匹配 |
| 2026-12-03 | 题库支持手动裁剪题图；设置页增加「模型使用一览」，标明每个角色和功能实际使用的模型、端点与 Key 来源 |
| 2026-12-02 | 知识单元全屏演示：保存时生成公式、表格、流程图和图表，Web 与 iOS 可播放，新增「有演示」筛选；iOS 纸卷拍照改为全屏相机 |
| 2026-12-01 | 纸质试卷批改：拍照识别、人工复核入库、同步学情；资料库显示原页与题图；语音输入接入 DeepSeek ASR；会话置顶 / 归档与执行过程 |
| 2026-11-30 | 接入 OpenCode Go；设置页模型下拉重做；出卷与答疑支持联网搜索 |
| 2026-11-28 | 资料可设置入库时不抽题目 |
| 2026-11-27 | 交卷后后台批改并通知；逐题讲解并发生成；错题讲解与举一反三由老师模型现场生成；知识抽取覆盖全书并核对出处 |
| 2026-11-26 | 绿色新视觉（banner / App 图标）；iOS 补齐网页端功能；架构图与 README 同步 |
| 2026-11-25 | 合并知识整理与答疑老师；知识挖掘支持手动新增；题目抽取改为后台任务；健康检查与一键重启 |
| 2026-11-24 | 新增题库：资料入库自动识别题目并打标签；新增技能来源管理与导入 |
| 2026-11-23 | 新增答疑老师与花生十三技能地图；扫描 PDF OCR 改进；做题草稿纸与分屏；单文件上传上限 500 MB |
| 2026-11-22 | 一键启动脚本、CI、贡献指南、MIT 许可证、AI 部署提示词 |
| 2026-11-21 | 费用统计与技能地图改版 |
| 2026-11-20 | 视频逐页理解、知识深挖、iOS 同步；README 重写为开源产品文档 |
| 2026-11-16 | 项目初始版本：多智能体辅导、资料库、考试与学情闭环；角色级模型参数 |

---

## 4. 怎么用

对话默认开启单助手试点。主助手直接查看指定答卷、阶段学情和技能，也能发起阶段报告；资料库维护和题库复核请求也可以直接交给它，或交给资料整理老师：查看资料逐页识别覆盖、重试失败页、切换 OCR/多模态模式、补/重匹配答案、核对套卷答案、批量复核待复核题、重裁题图，并在修改后复查结果。资料入库、学习计划和网上选题等请求仍由对应老师处理。网页「设置 → 模型接入 → 单助手试点」可切回原有分派流程，切换后下一条消息生效。

在资料库、考试中心、题库等网页里，点右下角「聊天」就能提问。小窗和首页共用会话，收起小窗或在功能页之间切换时会保留草稿。点小窗右上角的展开按钮，可在首页接着聊。输入框输入 `@` 或点「@资料」可以引用资料作为本轮上下文：助手会按问题按需检索资料片段，需要时读取原页或查看资料状态，并注明资料名和页码。

想追问某一条回答，可以点回答下方的「引用」，在 Web 端也可以直接在回答里选中文字后点「引用选中」。引用会显示在输入框上方，确认后再写问题，点 × 可取消。发送后的消息会保留引用卡片，点击卡片能跳回原消息。引用来源和摘录会以结构化 `quote` 字段随请求传给后端，由模型结合引用内容继续回答；旧会话不受影响。iOS 端同样支持整条引用、输入区引用卡片、发送后引用展示和点击跳回原消息。

做题卡住时找答疑老师。它管所有讲题的事：「这题为什么这么算」这类碎问题，以及想把一道题彻底拆开都找它。它会先去技能地图里找出对应的方法，再按那套步骤讲，而不是从头给你上一整节课。技能地图和资料库都覆盖不到时，才会联网查最新政策新闻，并在回答末尾列出资料来源。

每个角色可以单独配模型。日常问答用便宜的，出卷和改卷换强一点的，也可以接不同供应商。设置页内置 OpenAI、DeepSeek、OpenCode Go、硅基流动、Kimi、GLM、通义、OpenRouter、Ollama 等预设，也能填任意 OpenAI 兼容端点。

### 4.1 资料

支持 PDF、DOCX、TXT、Markdown、网页、图片、音频，以及 B 站 / YouTube 视频。

- 文档按标题层级切分，保留「资料 > 章节 > 小节」，PDF 会先去掉重复的页眉页脚和页码
- 网页优先走 DeepSeek 的抓取接口，失败回退本地解析
- 图片 OCR 优先使用 macOS Vision，也可使用安装了中文语言包的 Tesseract。本机识别结果不足时，可回退到已配置的 DeepSeek OCR
- 整份 PDF 建索引时会检查每页的文字量。配置 DeepSeek 官方 Key 后可对文字稀少的 PDF 分批做 OCR。未配置时，正文索引使用已有文字层，稀疏页仍保留原页引用
- 图形推理这类「题干在文字层、选项和图形是图片」的 PDF，纯文本抽题会拿不到完整选项；文字层抽不到题时会用多模态模型逐页识图，题干、选项、答案和原题裁剪图一起进题库，答案优先从资料末尾的「案例参考答案」等文字里匹配
- 视频先找字幕。没有字幕就本地 whisper 转写，然后抽帧、OCR、把讲解对齐到每一页，生成带时间戳和关键帧的笔记
- 语音输入和视频转写共用一套 ASR：配了 DeepSeek 官方 Key 时优先用官方 ASR，其次 OpenAI 兼容端点，最后退回本地 faster-whisper；非 WAV/Ogg 音频会先用 ffmpeg 转码
- 资料库的分块能直接打开原页；文字版 PDF 里的题图、图表会抽成独立图片显示，扫描件则显示整页原图

### 4.2 知识

知识和技能是两层东西，别混。

**题库**是单独的一块。上传的讲义、真题里如果带题目，入库时会自动切出来，识别题干、选项、答案，并打上细粒度标签——不是「数量关系」这种大模块，而是「牛吃草」「工程问题」「概率问题」「新闻类」「科普类」这种能直接用来筛题的标签。每道题可以打多个标签，在题库页可以按标签、模块、关键词筛选，也能手动改标签和难度。

出卷时按标签选题即可。你和出卷老师说「来一套牛吃草的题」，它就把这个标签传给组卷逻辑，只从这部分题里抽。

从 PDF 抽题时，会记录原页并保留识别到的跨页续文和共用材料。缺少作答材料或标准答案的题会进入「待复核」。展开题目可查看材料图和相关 PDF 原页。有明确来源页且缺少编号条件的题，可以点「从原页补读条件」，优先用本机 OCR 核对。补齐后的题仍需有可用答案才能进入普通组卷。

**知识挖掘**放的是单题深度分析。让答疑老师把这题拆开讲：考什么、怎么识别、每一步怎么走、坑在哪、换个条件怎么变。讲完你说「保存到知识挖掘」，这条分析才会入库。也可以直接在知识挖掘页点「手动新增」，自己写一条。

每条知识单元在保存时会同步生成一套全屏演示，用公式、表格、流程图、图表和示意图把考点讲清楚，而不是把文字放大。知识挖掘页每条右侧有「演示」按钮；旧数据或生成失败时点「生成演示」现场补上，筛选栏的「有演示」可以只看已经生成演示的单元。

知识挖掘里的「收藏知识」用来收重要知识记录：对话里 agent 整理出的结果下方有「收藏知识」按钮，点一下就把当前回答存进去；也可以直接对 agent 说「把这个结果收藏到收藏知识」，agent 会调用 `save_favorite_knowledge` 保存。知识挖掘页切换到「收藏知识」标签即可查看、搜索和删除，点击记录会进入独立详情子页，同一内容重复收藏会自动去重。

系统不再在资料入库时自动批量抽取。想要批量的，知识挖掘页右上角有「批量抽取」，按整份资料抽一遍，属于可选的补录入口。

**技能地图**放的是可反复套用的方法，比知识高一层。默认内置的是花生十三体系，按资料分析、数量关系、言语理解、判断推理、常识判断、申论、答题策略、备考规划八大块分好类，共两百多项技能。点开能看到考法、步骤、陷阱。

技能卡片会标注「自建」或具体技能包名（如「花生十三体系」），可以按来源筛选；点开技能可以编辑名称、说明和所属板块，也可以删除。自建指手动新增或从自己的资料抽取，导入指从「技能来源」安装的技能包。

想往技能地图里加新技能，在对话里明确说「把这个技能加到技能地图」，老师会先查是否重复，再问你确认，然后归到对应模块。技能地图按模块展示掌握状态：熟练、会用、了解、不清楚、待复习。掌握度优先用真实作答算，没练过的会标「知识点估算」，免得看着像精确数据。

加进去的技能，答疑老师马上就能用：它每次都从技能地图现查，不做缓存，所以没有「需要重启才生效」这回事。

**技能从哪来，在哪看。** 技能地图右上角有「技能来源」，列出每个来源装了多少项、覆盖哪些模块、什么时候更新的。内置的花生十三体系已经打包在 `backend/skillpacks/` 里，点一次「安装」就能装好，不需要联网。想装别的，填一个同结构的 git 仓库地址就行——仓库要有 `references/` 目录，每个 `.md` 对应一个模块，用「题型 N：xxx」「方法 N：xxx」这类小节拆分技能。导入会整体替换该来源下的旧数据，对话里手动新增的技能不受影响。

### 4.3 考试

按科目、模块、难度、题量组卷，30 题默认 28 单选加 2 简答。可以指定几道由 AI 从网上搜集整理的题目；AI 只摘录检索结果里题干、选项和答案齐全的题，不自己编，找不到会明确提示；生成失败会回退题库。按标签选题时，如果题库里没有对应题型，会提示换资料或生成 AI 网上选题，不会用其他模块的题凑数。命制常识判断、时政、申论类题目时，会先用 DeepSeek 搜索查一轮最新政策新闻，把检索到的资料带进命题提示词，题目说明里附上来源链接。

答题页自动保存答案，倒计时可以暂停和继续。时间到后请手动交卷。客观题直接判分，主观题按评分细则给分。配置改卷模型后会由模型评分，失败时回退到关键词匹配。

「按套卷」可以直接看 PDF 原卷，用电子答题卡作答，交卷后按已匹配的答案册判分。原卷模式可保留带图表或跨页的题目版式。报告出分后，可对单道错题点「生成错题解析」，也可在考试中心打开「错题集」集中复习。

原卷解析会保存题目定位及已核对的题干、选项和材料。推导失败后点「重试解析」可接着用这些资料。题号、页码或材料有误时，可点「重新读取原题」重新取证。已有讲解在重新解析失败时仍可查看。

### 4.4 纸质试卷批改

侧栏「纸质批改」可以把老师发的纸质卷拍下来：上传 1–30 张照片，多模态模型逐页识别题目、学生作答和正确答案，客观题和手写主观题都给分。识别结果先进复核页，题干、答案、分数、知识点、标签都能改；点「确认入库」之后才写入题库、生成一份纸卷考试报告并更新学情，不会自动污染数据。

需要到设置页「多模态模型（纸卷批改）」填一个支持图片输入的模型（例如 `deepseek-flash` 或 `gpt-4o`）。图形题保留整题裁剪图，题库、考试作答和报告里都会显示原题图片。iOS 端入口在「考试」页顶部。

识别流程带自愈能力：断网或上游超时会在页内自动退避重试，失败页由后台巡检继续自动重试；已识别的页面会跳过，不会重复消耗模型调用；后端重启或任务异常中断后，未完成的识别和入库任务会自动续跑。新建时如果上传或启动识别中途断网，再次点击「继续识别」会复用已创建的纸卷继续上传（同页码覆盖），不会重复建卷。

同样的后台自愈机制也覆盖交卷批改（持久化任务、退避重试和启动续跑，失败后可在报告页重试批改）、资料入库（含非 PDF）、抽题、知识抽取和套卷解析；Web 与 iOS 客户端对查询、删除、覆盖式写入和幂等操作增加瞬时断网自动重试。

报告里有逐题解析、评分细则命中情况和技能掌握度变化。

### 4.5 学情与费用

学情看板有模块雷达、最近两周的作答趋势、知识点热力图和薄弱点。「阶段学情」支持近 7 天、近 30 天和自定义日期，与之前等长的周期比较。客观正确率以已作答且可评分的客观题为分母，得分率单列，学习用时扣除考试暂停时间。阶段内的作答表现和当前掌握度分别查看。

在 Web 或 iPad 的「阶段学情」点击「生成阶段报告」，也可在单助手试点的聊天中指定日期生成。稍后回到看板，可查看生成进度、历史报告和对应答卷。相同范围有新判分后，再点生成即可取得新快照。模型解读失败时，可先看统计版并单独重试解读。

费用页按渠道区分：平台接的按月付费的不计单次费用，DeepSeek 官方按官网价算（含高峰/空闲时段），本地 Ollama 记作免费。搜索、抓取、OCR、语音转写、知识抽取以及 DeepSeek Harness 对话/阶段报告的 token 用量都会记录；费用页还会按角色列出各老师与 DeepSeek Harness 的 token 和成本，并在已接入渠道中展示 DSH 使用的端点与模型。

---

### 4.6 在聊天中调用 DeepSeek Harness

遇到复杂问题时，在 Web 或 iPad 的聊天输入区点「@DeepSeek Harness」再发送。消息里 `@` 的资料同样会交给 Harness 作为上下文，它可以用 `search_material_chunks` 按问题检索资料片段，需要时读取原页或查看资料状态。运行时会实时推送模型的思考过程和工具调用，回答上方会边执行边显示「思考与执行过程」：每个工具调用卡会像 DSH 客户端一样展示工具名、参数和返回结果，完成后可展开查看；它会收到近期对话、与问题相关的业务上下文，并可通过本机业务工具实际处理问题：查找资料、查看入库与套卷状态、读取题本和答案册页面文字、保存核对后的套卷答案，以及复核题库待复核题——列出待复核题、从已解析答案表查答案、批量保存答案并移入可练、补存或补读材料、重裁题图或调用多模态模型定位裁剪框、重新解析套卷裁图。回复保存到同一会话，发完这条后恢复普通助手。

DSH 对话运行在完整的 `sdk` profile 上（与 DSH 客户端一致的文件、命令、网页检索、子代理、计划等 Harness 工具，并保留项目业务工具），不再强行限制 4096 输出 token，沿用模型自身的输出上限（DeepSeek 官方 256k、OpenCode Go 模型按目录 384k）。上下文注入也做了扩展：携带最近 16 条对话；@ 多份资料时按每份资料分别检索更长的相关片段，`search_material_chunks` 默认返回 8 条、最多 20 条约 1200 字摘录，`read_material_pages` 一次最多读取 16 页、每页最多 12000 字，便于深度整理和跨资料对比。

例如直接说「花生片段阅读 600 题-题本下，还有几道套题的答案待核对，你帮我核对一下」。Harness 会先定位资料和待核对的套卷，再在答案册中定位对应页码并读取页面文字，确认【参考答案】后写回套卷答案、清除待核对标记，最后汇报每道题的依据和结果。也可以说「题库里答案缺失的待复核题，先帮我复核前 10 道」：它会按答案表和解析册核对后批量写回并把题目移入可练，缺原图或需要重裁的题可再让它调用多模态模型定位裁剪；大批量题库复核建议分批进行。只读状态类问题（如「练习题 24 套为什么只匹配到一部分答案？」）它也会用实时工具结果回答；终端和文件工具保持禁用，业务工具只操作公考私塾自己的数据库和 OCR 缓存。

```bash
cd backend
uv venv data/dsh-sdk
uv pip install --python data/dsh-sdk/bin/python 'deepseek-harness-sdk==0.3.0rc2'
```

后端支持 macOS 和 Linux。在 `backend/.env` 将 `STUDY_REPORT_DSH_PYTHON` 指向上面解释器的绝对路径，可用 `STUDY_REPORT_DSH_MODEL` 指定未在设置页填写模型时的默认模型。

在设置页「模型接入 → DeepSeek Harness（DSH）模型接入」可以单独配置 DSH 的 Base URL、API Key 和模型：点模型框右侧的「获取」可按当前端点拉取模型列表，点「测试 DSH」验证连通性。留空 Base URL 时沿用 DeepSeek 官方配置；选择 OpenCode Go 预设后，DSH 会通过 OpenCode Go 的 OpenAI 兼容网关调用模型（如 `deepseek-v4.1-flash`），自动附带网关要求的 `x-opencode-session` 请求头，并在费用页记为 OpenCode Go 用量；Key 留空时沿用全局默认模型（或角色）中配置的 OpenCode Go Key，也可以在 DSH 板块单独填写 `oc_sk_` Key。其它自定义 Base URL 按 Anthropic Messages 兼容端点处理。保存后下一条消息生效。

DeepSeek Harness 的对话任务默认最长运行 30 分钟；运行中会持续推送思考和工具进度，只有连续 15 分钟没有任何事件才会判定为无响应并停止。长任务建议分批执行。

若还希望将阶段报告的模型解读交给它，可单独设置 `STUDY_REPORT_ENGINE=dsh`。解读失败时，页面仍提供统计结果和重试入口。

## 5. 功能使用说明

这一节按「想做什么」组织，写清楚入口和操作顺序。第一次用可以先看「第一次使用」。也可以直接看[图文版使用说明](https://yijiejiang.github.io/kaogong-school/)，每个功能都配了界面截图。

### 5.1 第一次使用

1. `make start`，打开 http://localhost:3000
2. 设置 → 模型：选一个预设（OpenAI / DeepSeek / OpenCode Go / 硅基流动等），填 Base URL、API Key、模型名，点「测试」确认能通。顶部的「模型使用一览」会标明每个角色和功能实际用的是哪个模型
3. 按需补充可选能力：
   - DeepSeek 官方 Key：联网搜索、扫描 PDF OCR、官方 ASR
   - 多模态模型：纸质试卷批改、图片型 PDF 识题（没单独填写时，填了 DeepSeek 官方 Key 会默认使用 deepseek-flash）
   - 语音转写模型：对话语音输入、视频转写
   - DeepSeek Harness（DSH）：设置页「模型接入」填写 DSH 的 Base URL / Key / 模型；支持 DeepSeek 官方与 OpenCode Go（选 OpenCode Go 预设并填 `oc_sk_` Key）
4. 手机或 iPad：App 里「设置 → 扫码连接」，或用系统相机扫网页上的二维码

### 5.2 对话

| 想做什么 | 怎么做 |
|---|---|
| 问学习方法、看学情、出卷、排计划 | 直接说，辅导员会自动转给对应老师 |
| 基于某份资料回答 | 输入框输入 `@` 或点「@资料」选择资料再提问；老师会按问题检索资料片段，需要时读取原页并注明出处 |
| 看老师做了什么 | 回答上方的「执行过程」 |
| 回答中切换会话 | 直接打开其它会话，原会话会在后台继续回答，切回后仍能看到进度和结果 |
| 引用整条回答或消息追问 | 点回答或消息下方的「引用」，输入框上方出现引用卡片，可点 × 取消 |
| 只引用回答里的一段话 | Web 端在回答中选中文字，再点操作栏的「引用选中」 |
| 回到被引用的原消息 | 点击输入框上方或已发送消息里的引用卡片 |
| 保存单题分析 | 对答疑老师说「保存到知识挖掘」 |
| 置顶 / 归档 / 重命名会话 | 左侧会话列表的菜单 |
| 语音提问 | 输入框旁的麦克风（需配置 ASR 或本地转写） |

### 5.3 资料库

| 想做什么 | 怎么做 |
|---|---|
| 上传文件 | 资料 → 上传文件，支持 PDF / DOCX / TXT / Markdown / 图片 / 音频 |
| 导入网页 | 资料 → 导入网页，粘贴链接 |
| 导入视频 | 粘贴 B 站 / YouTube 链接；有字幕优先用字幕，没有就本地转写 |
| 看原文页 | 分块卡片上点页码或页图 |
| 换 Embedding 后重建 | 资料 → 重新索引 |
| 控制是否抽题 | 资料卡片上的「入库时抽题目」开关 |
| 检查 PDF 识别覆盖 | 展开资料，查看逐页覆盖及索引状态。可选择自动识别、OCR 或多模态识别后重新处理 |
| 导入题本和答案 | 选择题本套卷上传。带答案解析的题本可以复用原 PDF。答案分册时可补传答案 PDF |
| 看图表 / 题图 | 分块里的独立图片，或整页原图 |

### 5.4 题库

| 想做什么 | 怎么做 |
|---|---|
| 筛选题目 | 题库顶部按标签、模块、关键词筛选 |
| 改标签 / 难度 | 题目卡片里直接编辑 |
| 从资料重新识别 | 题库 → 选择资料 → 识别 |
| 看共用材料和原页 | 展开题目，查看「作答材料」、材料图或「查看 PDF 原页」 |
| 补读缺失条件 | 题库 → 待复核 → 展开题目 → 从原页补读条件。仅在能定位来源页且缺少编号条件时显示 |
| 手动裁剪题图 | 题库题目右侧的裁剪按钮，拖动框选后保存，题库和考试里的题图立即更新 |

### 5.5 出卷与考试

1. 考试中心 → 生成一套卷 → 按条件，设置科目、模块、难度和题量。练习已导入的题本时，选「按套卷」→「开始原卷作答」。请先为套卷匹配或录入答案
2. 用电子答题卡选择答案。答案会自动保存，可用计时按钮暂停和继续
3. 手动交卷后查看得分和判题结果。要看某道错题的分析，点「生成错题解析」

### 5.6 纸质试卷批改

1. 侧栏「纸质批改」；iOS 在「考试」页顶部
2. 新建，填标题 / 科目 / 模块，拍照或从相册选 1–30 张
3. 开始识别，等逐页识别完成
4. 复核：题干、选项、学生作答、正确答案、分数、模块、标签、知识点都能改；单页失败可以重试
5. 勾选要入库的题，确认入库，生成报告并同步学情

设置页要先填「多模态模型（纸卷批改）」，模型必须支持图片输入。

### 5.7 知识挖掘与全屏演示

| 想做什么 | 怎么做 |
|---|---|
| 保存一条单题分析 | 对话里说「保存到知识挖掘」，或知识挖掘 → 手动新增 |
| 收藏重要知识 | 对话回答下方点「收藏知识」；或对 agent 说「把结果收藏到收藏知识」；到知识挖掘 → 收藏知识查看 |
| 批量抽取 | 知识挖掘 → 选资料 → 批量抽取 |
| 审核 | 每条知识可以「通过 / 驳回 / 退回」 |
| 处理新知识点候选 | 筛选「新知识点」，点「创建知识点」 |
| 看演示 | 每条知识右侧「演示」；还没有演示的显示「生成演示」 |
| 只看有演示的 | 筛选栏「有演示」 |
| 重新生成 | 改了内容或生成失败后，再点「生成演示」 |

演示在保存知识单元时同步生成（批量抽取、对话保存、手动新增都会），随单元一起入库。内容包含封面、核心公式、识别信号、解题流程、例题、易错对比和记忆锚点，按知识类型自动选用公式、表格、流程图、柱状 / 折线图、SVG 示意图等表达方式。演示页支持方向键 / 空格翻页、手机左右滑动和目录跳转。

iOS：知识挖掘列表里同样有「有演示」筛选和「演示」按钮，点开是全屏网页演示，公式和图表与 Web 端一致。

### 5.8 技能地图

| 想做什么 | 怎么做 |
|---|---|
| 看掌握程度 | 知识 → 技能地图，按模块看熟练 / 会用 / 了解 / 不清楚 / 待复习 |
| 看技能细节 | 点技能，查看考法、步骤、陷阱 |
| 看技能来源 | 技能卡片右上角标注「自建」或具体技能包名（如「花生十三体系」） |
| 只看某类来源 | 技能地图的「来源」筛选：全部 / 自建 / 导入包 |
| 从 Git 仓库导入 | 技能来源 → 从 Git 仓库导入；可填来源名称，留空用仓库名 |
| 编辑 / 移动技能 | 点技能 → 编辑，可改名称、说明和所属板块 |
| 删除技能 | 技能详情 → 删除；导入的技能重新导入来源后可能恢复 |
| 新增技能 | 对话里说「把这个技能加到技能地图」，老师会查重并确认 |
| 安装技能来源 | 技能地图 → 技能来源 → 安装内置技能包，或填 git 仓库地址导入 |

### 5.9 学情、计划与费用

- 学情看板：模块雷达、正确率趋势、知识点热力图和薄弱点
- 阶段报告：学情看板 → 阶段学情 → 选择日期范围 → 生成阶段报告
- 周计划 / 周报：让辅导员排计划和生成周报，数据来自真实作答
- 错题集：交卷后会记录错题，从考试中心或报告进入
- 费用：费用页按渠道统计调用量和金额，设置页可以填单价

### 5.10 iOS

- 扫码连接：设置 → 扫码连接；连接历史里可以切换后端
- 语音输入：对话输入框旁的麦克风
- 草稿纸：考试作答时打开，Apple Pencil 手写，每题一页
- 原卷批注：原卷作答时可用 Apple Pencil 直接在 PDF 上书写，笔尖颜色和粗细可调。支持双击的 Apple Pencil 可按系统手势设置在笔尖和橡皮擦之间切换
- 纸质批改：考试页顶部卡片
- 知识演示：知识挖掘 → 演示

---

## 6. 快速开始

需要 macOS（图片 OCR 和 iOS 用得上，后端本身跨平台）、Python 3.12、[uv](https://docs.astral.sh/uv/)、Node 20+、`ffmpeg`。

```bash
git clone https://github.com/yijiejiang/kaogong-school.git
cd kaogong-school

make install
make start
```

`make start` 会检查环境，缺 `.env` 自动从示例复制并生成随机密钥，然后同时起前后端，等两边都就绪才提示完成。Ctrl-C 一起停。

打开 http://localhost:3000，去「设置」填模型地址和 Key。

没有 Key 也能完整走一遍流程：

```bash
make demo
```

演示模式会返回固定的学情、试卷和知识库回答。资料入库用本地哈希向量，不需要 Embedding Key。想切回真实模型，把 `backend/.env` 里的 `MOCK_LLM` 改成 `0` 再 `make start`。

端口被占用时：

```bash
BACKEND_PORT=8010 FRONTEND_PORT=3010 make start
```

### 6.1 界面没反应了

先看后端是「忙」还是「卡死」：

```bash
make doctor
```

- 有响应 → 后端活着，可能只是在大批量写库，等一会儿就好
- 没响应 → 进程卡死，一条命令重启后端（前端不用动）：

```bash
make restart
```

`./doctor.sh restart` 会先探测健康状态，健康时不会误重启；确实要强制重启时用：

```bash
./doctor.sh restart --force
```

### 6.2 拿一条视频试试

打开「资料 → 导入网页」，粘一个 B 站或 YouTube 课程链接，等入库完成，展开就能看到逐页笔记和关键帧。

视频没字幕的话，建议先装本地转写：

```bash
cd backend
uv add faster-whisper
# 想要更准可以设 ASR_LOCAL_MODEL=medium
```

---

## 7. 配置

大部分配置在网页「设置」里改就行，也可以写进 `backend/.env`。

| 变量 | 作用 |
|---|---|
| `APP_SECRET_KEY` | 加密存 API Key 用的，换了要重新填 Key |
| `MOCK_LLM` | `1` 演示模式，`0` 真实模型 |
| `SINGLE_ASSISTANT` | 学习者尚未保存偏好时的后端默认值，默认为 `1` |
| `ASSISTANT_EXAM_WRITES` | 默认 `0`，单助手试点开启后可设为 `1`，允许从聊天发起题库组卷 |
| `DATABASE_URL` | 默认 SQLite，可以换成 PostgreSQL |
| `PUBLIC_BASE_URL` | 二维码里用的地址，Tailscale 或隧道地址填这里 |
| `LLM_API_BASE` / `LLM_API_KEY` / `LLM_DEFAULT_MODEL` | 全局模型默认值 |
| `LLM_EMBEDDING_MODEL` | 留空用本地 `hash-384`，填了就调 Embedding API |
| `DEEPSEEK_API_KEY` | 可选，联网搜索、扫描 PDF OCR、短音频转写 |
| `TAVILY_API_KEY` | 可选，DeepSeek 搜索不通时的兜底 |
| `ASR_LOCAL_MODEL` | faster-whisper 模型，默认 `small` |
| `ENABLE_KNOWLEDGE_EXTRACTION` | 入库后是否自动抽知识单元，默认关闭（改由对话中明确要求时保存） |

Key 在数据库里加密，接口只返回打码后的值。`backend/.env` 别提交。

网页设置里的单助手开关按学习者保存，优先于后端默认值。API 调用可传 `assistant_mode: "legacy"`，已有客户端的 `continue_with` 也会继续走指定老师。阶段报告与原卷解析使用现有数据库的任务表，无需手动迁移。

---

## 8. 架构

```mermaid
flowchart LR
    U[Web / iOS] -->|REST + SSE| API[FastAPI]
    API -->|传统模式| C[辅导员]
    API -->|默认开启| A[单助手]
    API -->|手动 @| DSH[DeepSeek Harness]
    DSH --> CTX[只读业务上下文]
    CTX --> LIB
    CTX --> EX
    CTX --> AN
    C --> S[学习督导]
    C --> E[出卷老师]
    C --> G[改卷老师]
    C --> T[答疑老师]
    C --> R[资料搜集]
    C --> O[资料整理]

    T --> LIB[资料库 / 知识库]
    G --> EX[考试 / 错题 / 掌握度]
    S --> AN[学情 / 计划 / 通知]
    R --> WS[联网搜索 / 网页抓取]
    O --> LIB
    A --> AN
    A --> EX
    A --> SK[技能地图]
    A --> LLM[OpenAI 兼容模型]
    A -->|学习计划| S
    A -->|网上选题| E
    A -->|资料入库| R
    API --> JOB[数据库后台任务]
    JOB --> AN
    JOB --> EX

    LIB --> EMB[Embedding + 检索]
    LIB --> EXT[知识单元 / 技能抽取]
    EXT --> SK
    EX --> SK

    C --> LLM
    E --> LLM
    G --> LLM
    T --> LLM
```

分层细节在 [docs/architecture.md](docs/architecture.md)。

本次试点通过了本地后端回归、Web 生产构建和 iOS 模拟器编译。后台续跑和原卷取证使用合成答卷及模拟模型验证。真实模型对照、PostgreSQL 并发和 iPad 实机交互待验证。

---

## 9. iOS

```bash
open ios/KaogongSchool.xcodeproj
```

原生 SwiftUI，最低 iOS 17。对话、学情、考试、资料、题库、知识挖掘、技能地图、费用、设置都在，另外支持视频关键帧、扫码连接和连接历史。对话里的「执行过程」、会话置顶、归档和重命名也跟 Web 端一致；回答和消息支持整条引用、复制、引用卡片展示与点击跳回原消息（选中片段引用目前在 Web 端使用）。

知识挖掘里可以按「有演示」筛选，点每条知识的「演示」全屏播放；演示页由后端提供，公式、表格、流程图和图表与 Web 端一致。资料库支持多文件上传与「存资料供检索 / 抽题目」用途、PDF 识别模式与 OCR 服务、题本后补答案 PDF、逐页覆盖查看与单页/待处理页重试；题库支持裁剪题图；学情看板展示模块掌握度雷达、近 14 天得分率、知识点热力图、预警与考试倒计时，并可一键生成本周计划；设置页支持单助手试点开关、模型连通性测试（全局/角色/识图/DSH）、平台预设和功能模型一览；费用页展示每日费用、最近调用与 OpenCode Go 价目。iPad 非 PDF 单题题卡竖向居中显示，单题作答不显示上一题/下一题栏。

原卷作答时，iPad 的「专注答题」会收起外层界面，保留电子答案区和草稿纸入口。点题号可在有可靠页码时跳到对应原页。PDF 批注按原页保存，草稿按题保存。

iPad 连后端最省事的办法：

1. Mac 和 iPad 连同一个 Wi-Fi
2. `make backend-lan` 起后端（监听 `0.0.0.0`）
3. 网页「设置 → 用 iPad / iPhone 扫码连接」，用系统相机或 App 内扫

不在同一个网络就上 Tailscale，步骤见 [deploy/tailscale.md](deploy/tailscale.md)。打 TestFlight 看 [deploy/testflight.md](deploy/testflight.md)。

### 9.1 没有苹果开发者账号能装吗

能。99 美元/年的开发者计划（Developer Program）只影响上架 App Store 和分发 TestFlight，自己在设备上装不需要它。

**免费 Apple ID 就能做的事**

用普通 Apple ID 登录 Xcode，把 iPhone / iPad 插到 Mac 上直接运行：

1. Xcode 打开工程，Target → Signing & Capabilities
2. Team 换成你自己的 Apple ID（Add an Account 里登录后就会出现「个人团队」）
3. Bundle Identifier 改成唯一的，例如 `com.yourname.kaogong`
4. 选中你的设备，Run

限制：

- **签名 7 天过期**，过期后 App 打不开，要重新连 Mac 跑一次
- 最多 3 台设备，同时只能有 10 个 App ID
- 不能安装到别人设备上分发

**只想要长期使用又不想付费**

- 用免费的 **iOS App Store 的 TestFlight 不行**（需要付费账号），但可以自己用 Xcode 装
- 或者干脆用 Web 端，Safari「添加到主屏幕」，功能和 iPad 版几乎一致，PWA 壳无需签名

**必须付费的情况**

- 要发给别人测试（TestFlight）
- 要上架 App Store
- 需要用无线调试、后台能力、CloudKit 等需要 entitlement 的功能
- 希望签名一年有效、不用每 7 天重装

工程不含任何人的团队 ID。首次打开 iOS 工程前，先建本地签名配置：

```bash
cp ios/Config/Signing.local.xcconfig.example ios/Config/Signing.local.xcconfig
```

然后在 `Signing.local.xcconfig` 里填上自己的 `DEVELOPMENT_TEAM`。这个文件已被 `.gitignore` 忽略，不会提交。
Team ID 可以在 Xcode → Settings → Accounts，或 developer.apple.com 的 Membership 页面查到。

---

## 10. 部署

本机常驻：

```bash
make install-service    # launchd 开机自启
make service-logs       # 看日志
make uninstall-service  # 停掉并移除
```

要 PostgreSQL：

```bash
make infra
# 然后把 DATABASE_URL 改成 postgresql+asyncpg://...
```

Cloud Run 见 [deploy/cloudrun.md](deploy/cloudrun.md)。上传目录现在是本地磁盘，公网部署前最好接个对象存储，顺便把登录鉴权补上。

---

## 11. 让 AI 帮你部署

把下面这段丢给你电脑上的 Claude Code、Codex 或 Cursor，它会自己检查环境、装依赖、起服务、验证。

```text
你是我的部署助手。请在这台电脑上部署开源项目「考公私塾」：
https://github.com/yijiejiang/kaogong-school

结构：backend（Python 3.12 + FastAPI + Google ADK）、frontend（Next.js 15）、ios（SwiftUI，仅 macOS）。
目标：把 Web 端跑起来，能打开 http://localhost:3000 并正常对话。不用管 iOS。

一步一步来，每步做完先报结果。失败就停下来说原因和可选方案，不要跳过：

1. 环境检查
   - git、uv（https://docs.astral.sh/uv/）、Node 20+、pnpm、ffmpeg
   - macOS 再看一下 Xcode Command Line Tools
   - 缺东西先给安装命令，等我确认再装

2. 拉代码
   - git clone https://github.com/yijiejiang/kaogong-school.git
   - 确认 README.md、Makefile、backend/、frontend/ 都在

3. 后端配置
   - 先看 backend/.env 在不在；不在的话从 backend/.env.example 复制一份
   - 生成随机 APP_SECRET_KEY 写进去，别用默认值
   - 问我有没有 LLM 的 Base URL、API Key、模型名
     有就写进 LLM_API_BASE、LLM_API_KEY、LLM_DEFAULT_MODEL
     没有就把 MOCK_LLM 设成 1，先用演示模式
   - 提醒我别提交 backend/.env

4. 装依赖
   - 后端：cd backend && uv sync
   - 前端：cd frontend && pnpm install（没 pnpm 就用 npm，并说明区别）

5. 启动和验证
   - 首选 `make start`：它会自己检查环境、起前后端、等两边就绪
   - 想分开起也行：
     后端 cd backend && uv run uvicorn app.main:app --reload --port 8000
     （演示模式加 MOCK_LLM=1）
     前端 cd frontend && pnpm dev
   - curl http://127.0.0.1:8000/api/health 应该返回 status: ok
   - 打开 http://localhost:3000，确认界面能加载
   - 发一句「你好」，确认有回复
   - 起不来先跑 `./doctor.sh` 看是卡住还是没起来

6. 可选项（先问我，别自己决定）
   - Embedding：本机有 Ollama 的话可以用 qwen3-embedding:0.6b，填到设置页后重新索引
   - 视频转写：cd backend && uv add faster-whisper，设 ASR_LOCAL_MODEL=small
   - DeepSeek 官方能力：设置页填官方 Base URL 和 Key
   - OpenCode Go 订阅：设置页选「OpenCode Go（订阅制）」预设，填 oc_sk_ Key；点模型输入框旁的刷新按钮可直接拉 Go 模型目录。DSH 板块选 OpenCode Go 时，Key 留空会沿用这里配置的全局 OpenCode Go Key
   - 局域网给 iPad 用：make backend-lan，然后扫码
   - 开机自启：make install-service

7. 收尾
   - 告诉我前后端地址、现在是演示模式还是真实模型、开了哪些可选能力
   - 列出执行过的命令，以及跳过或失败的地方

注意：
- 报错先看日志，别直接重装，也别删 backend/data/
- 不要改 backend/.env.example，不要提交密钥
- 8000 或 3000 被占用的话，先告诉我是什么进程，我同意了再换端口
- 每步都要真的跑过并验证，不要假设成功
```

跑完可以继续让同一个 Agent 帮你上传资料、配模型或者排查问题。

---

## 12. API

| 分类 | 接口 |
|---|---|
| 对话 | `POST /api/chat/stream`、`GET /api/chat/sessions` |
| 资料 | `/api/materials/*`、`POST /api/search` |
| 题库 | `GET /api/questions`、`GET /api/questions/tags`、`PATCH/DELETE /api/questions/{id}`、`POST /api/questions/extract/{material_id}` |
| 知识 | `/api/knowledge/tree`、`/units`（含手动新增）、`/units/{id}/presentation`（演示 JSON / 重新生成）、`/units/{id}/presentation.html`（全屏播放页）、`/skills`、`/skill-map`、`/skill-sources` |
| 考试 | `/api/exams/*`、`/api/attempts/*` |
| 学情 | `GET /api/analytics/study-period`、`GET/POST /api/analytics/study-reports`、`GET /api/analytics/study-reports/{id}`、`POST /api/analytics/study-reports/{id}/retry`、`/api/plan/*` |
| 费用 | `GET /api/analytics/usage`、`GET /api/analytics/billing` |
| 通知 | `/api/notifications/*` |
| 语音 | `/api/asr/status`、`/api/asr/transcribe` |
| 连接 | `/api/connect/info`、`/api/connect/qr.png` |
| 设置 | `/api/settings`、`/api/settings/models`、`/api/settings/test` |

按学习者隔离的接口都收 `user_id` 查询参数，Web 和 iOS 会自动带上当前学习者。

题目抽取是异步的：`POST /api/questions/extract/{material_id}` 立即返回 `job_id`，再用 `GET /api/questions/extract/jobs/{job_id}` 查进度。几百道题的资料要跑几分钟，同步请求会先被浏览器超时掐断。

---

## 13. 评测

资料打标和检索有一套小评测集：

```bash
cd backend
uv run python scripts/evaluate_library.py
```

看 Top-1 知识点准确率、Top-3 标签召回、chunk 类型准确率和 Recall@5。用例在 [backend/evals/library_cases.json](backend/evals/library_cases.json)。

跑测试和编 iOS：

```bash
cd backend && uv run pytest -q

xcodebuild -project ios/KaogongSchool.xcodeproj \
  -scheme KaogongSchool -configuration Debug \
  -sdk iphonesimulator \
  -destination 'generic/platform=iOS Simulator' \
  CODE_SIGNING_ALLOWED=NO build
```

---

## 14. 已知问题

没做登录鉴权，只适合单人本机用。想放到公网，先补认证。

视频这块还比较粗糙：固定间隔抽帧，没有镜头检测，也没有视觉模型去理解图表。两小时的课第一次入库会等挺久。

字幕经常受平台限流或 Cookie 影响。拿不到字幕就退化到语音转写，再不行只能索引简介。

本地 `small` 模型转中文考公术语还有同音错字，「截位直除」偶尔会变成「截位值除」。要更准就换 `medium`，代价是慢不少。

题目到技能的匹配目前是知识点加文本信号的启发式，信号不明显时会退回该知识点下置信度最高的那个技能。

旧作答不会自动回填技能级掌握度。新做的练习会正常更新。

影印件识别可能漏掉题号、条件或图表。待复核题可回看原页，部分缺少编号条件的题支持单题补读。套卷可以直接按原 PDF 练习，判分仍需要答案册。解析篇可以用于核对答案，系统识别到资料主要是参考答案和解析时会跳过自动抽题。

题目抽取是后台任务，中途刷新页面任务会继续跑，但进度条会丢，重新点一次才看得到。

知识演示随知识单元保存时同步生成，批量抽取会比以前多花几分钟；生成失败不影响知识入库，单条再点「生成演示」即可。演示里的公式、表格和示意图由模型生成，个别图形可能不够精确，以文字结论为准。

费用是估算。设置页单价填 0 时只统计 token，不算钱。

---

## 15. 参与

Issue 和 PR 都欢迎，比较想要的是：更多题库和评测案例、技能分类的设计意见、视频关键帧识别的改进、iOS 和 Web 的交互细节。

提之前看一眼 [CONTRIBUTING.md](CONTRIBUTING.md)，顺手跑一下：

```bash
cd backend && uv run ruff check app tests scripts && uv run pytest -q
```

改了资料解析或检索，再跑一遍上面的评测脚本。`backend/.env`、Key、数据库和上传的资料都别提交。

---

## 16. License

[MIT](LICENSE) © 2026 yijiejiang

---

关键词，方便搜索：考公、公考、公务员考试、国考、省考、事业单位、行测、申论、资料分析、数量关系、判断推理、言语理解、常识判断、科学推理、错题本、学习计划、AI 家教、知识库问答、RAG、知识图谱、多智能体、Agent、Google ADK、LiteLLM、DeepSeek、Ollama、自托管、本地部署、SwiftUI、Next.js、FastAPI。

English: Chinese civil service exam, gongkao, kaogong, exam prep, AI tutor, study assistant, multi-agent, RAG, self-hosted, local-first.
