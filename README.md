# EchoRead · 回声阅读

> An audiobook reader for English learners: listen, read along sentence by sentence, annotate any word, review what you wrote.

你有一段有声书，也想把它的文字摊在屏幕上：听一句、看一句，遇到不认识的词点一下就写注释，过几天再回来复习。EchoRead 就是干这个的。

**在线试用**：<https://embracelife.github.io/echo-read/> —— 不用 clone，点开就能听那 72 秒公版样带、点词写字、进复习台。想说清楚的是：Pages 上只是个静态演示，你的笔记存在你自己的浏览器里，不经过任何服务器。

它不是一个网站服务，是一份**纯静态的本地小应用**：没有框架、不连 CDN、不登录、不上传任何东西。你的音频、你的笔记都留在你自己的电脑上。

![主界面](docs/main.png)

## 快速开始

```bash
git clone https://github.com/EmbraceLife/echo-read.git
cd echo-read
bash start.sh            # 默认 http://localhost:8793
```

仓库自带一段 72 秒的公版样带（《爱丽丝漫游奇境》开头，Project Gutenberg 文本 + 本机 TTS 合成），clone 下来就能直接听到、点到、写到，不用先准备任何素材。

**为什么不能直接双击 `index.html`**：浏览器在 `file://` 下会拦掉 `fetch` 读 JSON，页面会白屏。必须走这个本地服务。`serve.py` 做三件 `python3 -m http.server` 不会做的事：支持 `Range`（跳句时才不用把整章 30MB 的 mp3 先下完）、`Cache-Control: no-store`（改完 css/js 刷新立刻生效）、补齐 `.mp3` / `.json` 的 MIME。

需要 Python 3.7+。`LAN=1 bash start.sh` 可以让同一个 Wi-Fi 下的手机、pad 也连进来。

## 能做什么

| 能力 | 说明 |
|---|---|
| 整章连听 | 一句接一句自动往下走，句子高亮跟着音频跑 |
| 左右跳句 | `←` `→` 按整句跳，跳完即播 |
| 点词 | 点任意一个词，只播这一句然后停下，同时弹出注释卡；没有注释就直接写 |
| 注释 | 词条存 Markdown，`⌘/Ctrl+Enter` 渲染排版；鼠标悬停就出小窗预览，不用点开 |
| 短语 | 按 `P` 把选中的连续几个词合成一条短语注释（`good-for-nothing` 这种也算一个词条） |
| 复习台 | 所有注释过的词与句集中在一处，按「生词 / 表达 / 语法 / 待补 + 幽默 / 启发」打标签筛选，一键串起来播放 |
| 两档搜索 | `Keyword 精确`（子串，漏一个字母就搜不到）与 `Fuzzy 模糊`（字符子序列，`dursly` 也能命中 `Dursley`），能同时搜词条、注释正文和全书原句 |
| 每句 N 遍 | 复习时同一句重复 1–10 遍，遍数在设置里改 |
| 定时播放 | 顶栏设「多少分钟 × 几轮」，从当前这句开始读，读完自动停；跨章会自动接下去 |
| 黑屏 | 睡前只想听不想看，`B` 一键全屏纯黑，音频照播，`Esc` 或点一下退出 |
| 基线 / 前锋线 | 两条书签，各只留一条：基线 = 扎扎实实学到的那一句，前锋线 = 探索到的最远边界。按住 Ctrl（或 ⌘）把鼠标停在某句上，这句话正中间会浮出两个大按钮，点一下就打上标签；点顶栏的「基准线 / 前锋线」，直接从那一句往后自动播 |
| 高亮颜色 | 顶栏一个下拉，七种亮色（黄 / 橙 / 粉 / 绿 / 蓝 / 紫 / 珊瑚）挑一种给当前句上色，字也跟着换成这一色的对头色（黄配靛蓝、蓝配橙红），底和字永远拉得开；旁边的「轮换」点亮后，每读一句换一种，七色循环 |
| 卡片复习 | 复习台里的笔记自动拆成 Anki 式卡片（认词卡 + 原句挖空卡），顶栏胶囊显示今天有多少张；空格翻面，`1`–`4` 打分（忘记 / 有点难 / 还行 / 很熟），按 10 分钟 → 1 天 → 3 天 → 8 天 → 20 天的阶梯往回送，每天最多 10 张新卡 |
| 朗读复习 | 顶栏「🔊 朗读复习」不看卡片，直接把今天每张卡所在句子连同上句、下句读出来（原声 mp3，不靠 TTS）；只读不写，进度和额度不受影响 |
| 自动镜像 | 注释既存在浏览器里，也同步写到这套内容的 `data/<来源>/<书>/notes.json`，随时能备份、能搬走 |

![复习台](docs/review.png)

顶栏右侧有 `关于` 按钮和一个 GitHub 图标：前者开作者自我介绍页（`about.html`），后者直接跳这个仓库。

## 换成你自己的内容

页面顶部是三级下拉：**来源 → 书 / 课 → 章**。样例只是让你先跑起来，加自己的内容分五步：

### 1. 在注册表里登记

打开 `data/sources.json`，一套内容（一个来源、一本书或一节课）在 `books` 里占一条：

```json
{ "id": "sample/alice-01", "title": "Alice · 第一章（公版样例）",
  "index": "data/sample/index.json" }
```

`id` 是两段：`来源/书`，只能用小写字母、数字、连字符。同一个来源有多本书，就往下再加几条。

### 2. 放音频

```
audio/<来源>/<书>/ch01.mp3
audio/<来源>/<书>/ch02.mp3
...
```

一章一个 mp3，按 `chNN.mp3` 两位数字命名。放好就行，时长不用手填，脚本会探。来源是视频时，mp4 留在同一目录，用 `bash tools/mp4_to_mp3.sh 视频.mp4 ch01.mp3` 抽出 mp3，原 mp4 保留。

### 3. 放转写

先用 Whisper 这类工具把每一章转成带时间戳的 JSON，丢进 `data/<来源>/<书>/raw/chapter1.json`：

```bash
whisper ch01.mp3 --model small --language en --output_format json
```

转写出来的东西是**碎片**——它按停顿切，一句话常被切成三四块（`Mr.` / `and Mrs.` / 剩下半句）。这一步不用管，下一个脚本会把碎片粘回整句。

### 4. 生成句子文件和索引

```bash
python3 tools/build_data.py \
  --raw data/hp/book1/raw/chapter1.json \
  --book hp/book1 --ch 1 --index data/hp/book1/index.json \
  --audio audio/hp/book1/ch01.mp3 --title "Chapter 1"
```

它会写 `data/hp/book1/ch01.sentences.json`，并把这一章登记进这套的 `index.json`。一整本书可以一次跑：

```bash
python3 tools/build_data.py --raw-dir data/hp/book1/raw --book hp/book1 \
  --index data/hp/book1/index.json --audio-dir audio/hp/book1
```

粘句子的规则、`--gap` 怎么调，见 [`tools/README.md`](tools/README.md)。

### 5. 修听错的词（和 AI 一起做）

转写总会把专名听错（`Muggle` 听成 `muckle`）。这类错**不要在 raw 里改**，集中登记到这套内容自己的 `data/<来源>/<书>/corrections.json`：App 打开某一章时先套这张表，再分词。

表长这样，字段说明和一段可以直接粘给 AI 的提示词都在 [`data/README.md`](data/README.md)：

```json
{
  "v": 1,
  "items": [
    { "ch": 1, "from": "undersley-ish", "to": "unDursleyish", "why": "专名听错，原文是整词" }
  ]
}
```

注释不用预热：你在读的时候一条条写，App 会自动在这套内容目录下建 `notes.json`；想先批量生成也可以，格式见 [`data/README.md`](data/README.md)。

## 目录地图

```
index.html            单页入口
css/style.css         全部样式
js/app.js             主逻辑（三级选择、播放、跳句、注释、复习台、搜索、定时）
js/text.js            分词与词条匹配
js/md.js              注释的 Markdown 渲染
js/store.js           本地存储、注释镜像、设置（按书分桶）
js/cards.js           卡片复习（进度也按书分桶）
serve.py              本地服务：Range / no-store / MIME / POST /api/notes?book=
start.sh              一键启动
tools/build_data.py   转写 → 句子文件 + 这套的 index.json
data/sources.json     注册表：来源 → 书/课 → 章
data/<来源>/<书>/      句子文件、校正表、注释、进度
audio/<来源>/<书>/     这套内容的 mp3
docs/                 界面截图
```

## 快捷键

| 键 | 作用 |
|---|---|
| `←` `→` | 上一句 / 下一句 |
| `空格` | 播放 / 暂停 |
| `R` | 开 / 关复习台 |
| `P` | 标记短语 |
| `L` | 本句循环 3 遍 |
| `S` 或 `⌘ ,` | 开 / 关设置 |
| `T` | 定时播放开 / 关 |
| `B` | 黑屏开 / 关 |
| `Esc` | 退出黑屏 / 关掉面板 |
| `⌘/Ctrl + Enter` | 在注释框里渲染 Markdown |

带 `⌘` / `Ctrl` / `Alt` 的组合键整体让给浏览器：`⌘R` 刷新、`Shift⌘R` 硬刷新都不会被这些单键快捷键抢走。

## 定时播放与黑屏

顶栏标题右侧：`30 分` `×2` `▶ 开始` `◐ 黑屏`。

- 起点永远是**当前这一句的开头**，不用另填
- 时长 1–60 分钟，轮数 `×1 / ×2 / ×3 / ×5`；轮次读满跳回起点重读同一段
- 计时按**媒体时间**（跟顶栏 `1:24 / 31:48` 一致），0.9x 下 30 分钟大约是 33 分钟真实时间
- 一轮里读到本章末尾自动进下一章，从 0 秒继续，剩余时长不变
- 最后一轮最后 8 秒音量渐弱 → 暂停 → 按钮变回 `▶ 开始`
- 定时期间申请 Screen Wake Lock，屏幕不会变暗、不进屏保；合盖仍是整机睡眠，音频必断
- 黑屏是纯黑遮罩：LCD 上背光还在，只是不漏字；想要像素真不发光得靠 OLED 或把亮度拉到最低

## 你的数据在哪

| 东西 | 位置 |
|---|---|
| 注释（浏览器内） | `localStorage` 的 `hp-notes-v1` |
| 注释（磁盘镜像） | `data/<来源>/<书>/notes.json`，上一版留在 `.prev.json`；注释、位置、卡片都按 `bookId` 分桶 |
| 设置 | `hp-settings-v1`（领先毫秒、字号、深色、速度档、搜索模式、每句几遍、定时时长与轮数） |
| 阅读位置 | `hp-pos-v1` |

导出 / 导入在设置面板里，是整份 JSON，换机器直接带走。

## 未来方向（roadmap，还没做）

现在这套已经能「听一句、看一句、点词写注释、进复习台、搜卡片」。接下来想把它从**有声书**扩到**优质视频讲解**：

- **素材来源不止书**：以后会把 Jeremy Howard、Karpathy 这些 legend 的视频也拆成 MP3 + transcript，放进同一套「来源 → 书/课 → 章」目录。想听到本人是怎么把一个概念讲清楚的——直接刷完整视频不方便，所以把他们的话摘出来、总结、拼成更完整也更好带的片段。
- **声音可以克隆**：片段尽量保留本人音色（声音克隆），既有他们最精华的问题和回答，又还是他们自己的声音，听的时候更容易有共鸣。
- **问答也做成卡片**：现有的生词 / 关键词 / phrase 标记方式保留；再给「问」「答」两个标记按钮，点亮之后这组问答就收进 Anki 卡片，能进复习台、能被搜索。最终是一个既能看、能听、又能读的复习环境。

> 以上是方向和待办，代码里还没实现；目录结构已经按「来源可扩展」留好了位置，加视频内容不用再改架子。

## 许可

代码 MIT。仓库里不包含任何有版权的书或录音；样例音频是公版文本（Project Gutenberg）加本机 TTS 合成，随仓库一起分发没有问题。自备的音频与文本请确保你有权使用。

作者：Kenny（深度碎片）· 与豆包（AI）协作完成 · 自我介绍与来龙去脉见 [关于页](about.html)，过程细节见 [PROGRESS_LOG.md](PROGRESS_LOG.md)。
