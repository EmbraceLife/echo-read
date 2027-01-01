# 进展日志 · PROGRESS_LOG

这份日志按「为什么改」而不是「改了什么文件」来记。倒序读能看到它怎么从一个「只想边听边看」的念头长成现在这样；顺序读能看到每一步是被什么真实的不便逼出来的。

---

## 阶段 1 · 先把「听」和「看」放在同一屏

最初的诉求很朴素：有声书在耳机里念，文字在屏幕上滚，但两边对不上——听到哪一句了得自己找。于是先做底座：一章一个 mp3、一份带时间轴的句子文件，播放时按 `start/end` 高亮当前句，`←/→` 按整句跳。

这一步定下了整条路的地基：**句子是唯一的坐标**。所有后面的功能（点词、循环、复习、定时）都以「第几句」为单位，而不是以「第几秒」为单位。

## 阶段 2 · 点一个词，只听这一句

读的时候真正卡住的是某一个词，不是整段。所以点词应该做两件事：把这一句再放一遍（听清它在这个语境里怎么念），同时把注释摆出来。

一开始只有「点词 = 弹出一个小窗」，后来改成「点词 = 只播这一句，然后自动暂停」——这样耳朵不会跑到下一句去。注释是 Markdown 原文，`⌘/Ctrl+Enter` 渲染排版；悬停 220 毫秒出小窗、移开 520 毫秒才收，为的是鼠标划过去看注释时别一闪就没。

## 阶段 3 · 注释不能只活在浏览器里

写了几天才意识到风险：注释全在 `localStorage`，清一次缓存就全没了。于是加了磁盘镜像：每次保存都把整份 `data/notes.json` `POST` 给本地服务，服务端原子写、留一份 `notes.prev.json` 备份。写入路径只有一个，不做通用上传。

顺带解决了另一个问题：早期把专名听错时写的注释，在改正拼写后会对不上。于是有了「旧 key 自动搬家」——按校正表把 `w:undersley-ish` 上的注释挪到 `w:unDursleyish`，内容一条不丢。

## 阶段 4 · 把散落的注释变成一条复习线

注释越写越多，第二个问题浮现：写过的东西不会自己回来找你。于是「生词本」改名成**复习台**，把词条、原句、标签（生词 / 表达 / 语法 / 待补，附加幽默 / 启发）放在一处，并给它三种播放方式：播一遍、循环、每句 N 遍。

这里踩过最多次坑的是**计数口径**。「搜索框空着的时候点播放，到底播几句？」前后改了三版：先是「每个词在全书所有出现位置」（数量巨大、和屏幕上看到的完全不符），再改成「你写过注释的那一句」，最后定成三态——

| 屏幕状态 | 播放什么 |
|---|---|
| 搜索框空、没选标签 | 你写过注释的那些句子（写入时记下 `at: {ch, si}`） |
| 搜索框空、选了标签 | 命中的词在全书出现过的句子 |
| 有搜索词 | 屏幕上那几条结果对应的句子 |

结论是「屏幕上说几句，就播几句」，一个数字对不上都算 bug。

## 阶段 5 · 搜得到，才找得回

复习台里加了三层搜索：词条 → 已收录的句子 → 全书正文。全书那层要跨 17 章现查，于是有了「先加载全书索引再筛」的做法，命中处金色高亮。

接着发现精确匹配太脆：少写一个字母就零结果。于是加了第二档 **Fuzzy 模糊**（字符子序列口径，`dursly` 能命中 `Dursley`），模糊命中的字母用金色虚线框标出来，明确区分「这是猜的」和「这是准的」。两档可以在顶栏一键切换，选择记进设置。

## 阶段 6 · 让手不用离开键盘

功能齐了以后，最常做的动作都该有键：`R` 复习台、`P` 标记短语、`L` 本句循环、`S` 设置、`⌘ ,` 也行。但第一版把所有单键都吃掉，`⌘R` 刷新页面也被抢——于是规则改成：**带 `⌘/Ctrl/Alt` 的组合键整体让给浏览器**，只有光秃秃的单键才归这个应用。

同一时期把「每句几遍」从写死的 3 变成设置里可改的 1–10，默认 3，复习台按钮文案跟着变（「每句 4 遍」）。

## 阶段 7 · 睡前听半小时

真实场景是躺着听，不想看屏幕、也不想它半路停。于是顶栏多了一组控件：`30 分` `×2` `▶ 开始` `◐ 黑屏`。

口径讨论得最久的是「30 分钟按什么算」。最后定**媒体时间**——和顶栏 `1:24 / 31:48` 同一个口径，0.9x 下 30 分钟大约是 33 分钟真实时间。好处是到点位置和进度条严丝合缝，跳回也精确到秒。

配套的几个决定：起点永远是当前这句的开头；一轮读完自动进下一章、从 0 秒继续；轮次读满跳回起点重读同一段；最后一轮最后 8 秒音量渐弱再停；到点后如果开着黑屏，就保持黑屏。定时期间申请 Screen Wake Lock，屏幕不变暗、不进屏保；合盖仍是整机睡眠，音频必断——这条救不了，写在 README 里。

「黑屏」是纯黑遮罩：LCD 上背光还在，只是不漏字；想要像素真不发光，只能靠 OLED 或者把亮度拉到最低。

## 阶段 8 · 拆掉私人数据，做成能给别人用的东西（2026-12-16 ~ 12-17）

到这一步，代码是好的，但它长在一个塞满私人素材的目录里：1 GB 音频、7127 句转写、几十条自己的笔记。要分享，只能分享壳。

于是做了三件事：

1. **数据全部剥离**：音频、原始转写、句子文件、笔记、校正表内容一律不带；每个文件夹只留一份 README，写清「这里放什么、哪些是脚本生成的、哪些是 App 自动生成的」。
2. **把手工活变成脚本**：过去「转写碎片 → 一句一行 + 时间轴 + index.json」是手工凑的，现在有了 `tools/build_data.py`，跑一条命令就能重建整本。这是公开版能独立跑通的关键。
3. **给一段能立刻跑的公版样带**：Project Gutenberg 的《爱丽丝漫游奇境》开头 10 句，用本机 TTS 合成 72 秒，句子时间轴由逐句合成时的真实时长算出来，精确到 0.01 秒。clone 下来 `bash start.sh` 就能听、能点、能写，不用先准备任何素材。

也在这一阶段定了名字：**EchoRead（回声阅读）**。声音先出来，文字跟着亮，像回声跟着你走。

## 阶段 9 · 高亮颜色：从一种变成七种（2026-12-17）

原来「读到的这一句」只有一个样子：不透明、加粗、左边一道暗红。够用，但读长段落时，眼睛还是需要更醒目的抓手。

于是在顶栏加两件东西：

1. **颜色下拉**：七种亮色——黄、橙、粉、绿、蓝、紫、珊瑚。当前句变成这个颜色：左边竖条上色，整句罩一层同色的很淡底。选一次就记住，下次打开还是它。
2. **「轮换」按钮**：默认关。点亮后每读一句换一种颜色，按句序七色循环，读完第七种回到第一种。开着的时候下拉跟着变色并被禁用，避免「我选的颜色为什么不生效」这种困惑。

实现上只有一件事需要小心：高亮是 `paintHi()` 画的，而它会在播放、跳句、换章、切深色时反复调用。所以颜色不在 CSS 里写死，而是每次按「当前句序号」算一次，写进行内样式；轮换和单色走的是同一条路径，只是取色下标不同（`S.hi % 7` 还是 `S.hl`）。深色模式下底色的透明度从 0.17 提到 0.26，不然在近黑背景上看不出来。
补一句：底色有了，字还是白的，读起来有点"荧光笔涂过、字被淹没"的感觉。于是给每色配了第二个颜色专门用在字上——取它的对头色（黄配靛蓝、橙配蓝、粉配墨绿、绿配洋红、蓝配橙红、紫配橄榄黄、珊瑚配天蓝）。深色模式下这套对头色换成浅一号的版本，因为底色在那时压得深，深字会糊。


## 阶段 10 · 两条线：基准线与前锋线（2026-12-17）

学到哪儿、探索到哪儿，本来是脑子里的事，一关页面就模糊了。所以给它两条看得见的书签，各只有一条，跟着句子走，不跟时间走。

1. **基准线**：扎扎实实学过、完全学会的那一句。挪动它，就是承认「我从这里往后都算会了」。
2. **前锋线**：探索到的最远边界。跳着翻、跳到后面听，先记住「我最远摸到这儿」。

怎么设：按住 Ctrl（Mac 上 ⌘ 也行）把鼠标停在某句上，那句话的正中间会浮出两个大号按钮（原来太小、又贴在左边，得眯着眼找），点哪个就挂哪个标签，句首会留下一个彩色小药丸。怎么用：点顶栏那两个字，直接从标记那句开始往后自动播 —— 这是两条线唯一真正的用途，不然它们只是装饰。

技术上两处小心思：一是标签存的是 `{ch, si}`（第几章第几句），不是秒数，所以重排、重建句子文件都不会错位；二是这两条线各只有一个槽位，设新的就把旧的顶掉，不需要「删除」这个动作。

---

## 还没做

- 词级时间戳、逐词高亮（现在只到句）
- 拖拽进度条自由定位
- 手机 / pad 的深度适配（能连上局域网用，但不是为触屏重画的）
- 云同步、账号
- 词条自动查词典 / 自动释义（注释由人写，工具只负责让它随时可得）

---

## 阶段 11 · 推送别再被 8 秒卡死

`start.sh` 原来给 ssh 只留 `ConnectTimeout=8`。可这个网络条件下，跟 GitHub 的 SSH 握手实测要 7 秒上下（同一条链路走 HTTPS 连上只要 0.2 秒），8 秒的墙正好卡在临界点上，时不时就"超时"。

现在改成 `ConnectTimeout=20`，加了 `ServerAliveInterval=10`，失败一次再补一次；再给 ssh 开了连接复用（`ControlMaster=auto` + `ControlPersist=600`），十分钟内第二次推送直接搭上现成的管道，实测从 4.1 秒降到 1.3 秒。推不上去也不再是静默失败：本地已经提交，下次 `bash start.sh` 会自动补推。

顺带记一笔为什么不改 HTTPS：HTTPS 快只是读公开仓库（匿名、不用表明身份）快；推送要带 token，本机 keychain 里那份 40 字符的凭据已经被 GitHub 判失效（`Invalid username or token`），换 HTTPS 等于每次认证失败。而且 `~/.ssh/config` 里 github.com 早就指向 `ssh.github.com:443`，跟 HTTPS 同一个端口，并不存在被墙的问题。

---

## 阶段 12 · 悬停小窗该走的时候就走

原来的规矩是：鼠标离开词，小窗留 0.52 秒；鼠标进到小窗里，就**无限期**不关。问题是这个小窗 400px 宽、最多 240px 高，紧贴在词下方 10px——你从词上挪开，八成会"路过"它，于是它就一直挂着不走，看起来像赖在那个词上好几秒。

现在的规矩：

- 离开词 → 最多留 **1 秒**，到点就收。
- 进小窗想读，要**停够 0.3 秒**才算数；只是划过去，照旧按 1 秒收。
- 从词挪到另一个**没写过笔记**的词，不再取消旧的关闭计时（以前这一下会把计时清掉，小窗就永远留着）。
- 鼠标彻底离开正文区（且不是朝小窗方向走），立刻收。

---

## 阶段 13 · 笔记自己长成卡片（P0）

复习台里躺着一堆整理好的笔记，却只能"看"，不能"考"。这一阶段把它接上：**笔记 → 卡片 → 打分 → 回来**。

- 原料是 `data/notes.json` 里现成的骨架（`**什么意思**` / `**情感色彩**` / `**这里的用法**` + `> 原句`），按小标题切，不用 AI 现场生成。
- 两种卡：**认词卡**（正面词、背面意思 + 情感色彩）、**原句挖空卡**（正面把原句挖成 ＿＿＿、背面答案是哪个词）。
- 排程用极简 SM-2：忘记 → 10 分钟；有点难 → 间隔减半；还行 → 按 ease 往上走；很熟 → 再多跳一档。阶梯 1 → 3 → 8 → 20 → 45 天。
- 每天最多 **10 张新卡**，同一个词一天只放一张（不然一个词的三张卡能吃掉半天的配额）；到期复习不限量。
- 顶栏胶囊 `待复习 N`，hover 显示 `新卡 x · 复习 y`；卡片页顶部也写 `新 x · 复习 y · 本轮 a/b`。
- 卡片背面两个按钮：**🔊 朗读这句**（留在卡片上听原声那三秒）、**回到原文**（跳到第 N 章那一句停住）。
- 进度存两处：浏览器里一份（`hp-srs-v1`），本地跑服务时再镜像到 `data/srs.json`（走新加的 `POST /api/srs`，原子写 + `srs.prev.json` 留上一版），开机时 `GET /api/srs` 读回来合并——谁的复习次数多就听谁的。公开仓库（Pages）上只有 localStorage 那份，`data/` 不外发。
- 中途点「回到原文」或关窗不算放弃：队列留在内存里，顶栏胶囊变成 `继续复习 N`，点它就从原来那张接着做，不重排。

代码在 `js/cards.js`（新文件，已加入 `sync_public.sh` 白名单），正文只借出两个接口：`window.__hpCardJump(ch, si, mode)`。

---

## 阶段 14 · 那几行 "Request timed out" 到底是什么

终端里时不时冒出来的：

```
! Request timed out: TimeoutError('timed out')
```

既不是 git，也不是网络，更不是别的项目串台——它是 **`serve.py` 自己的日志**，被我那次把 stderr 噪音统一加 `!` 前缀的手法给"放大"了。

来路：`serve.py` 里 `timeout = 5`（空闲连接晾 5 秒就断开，免得挂一堆线程）。浏览器 HTTP/1.1 会留着 keep-alive 连接不用，晾过 5 秒，Python 的 `http.server` 就调 `log_error("Request timed out: %r", e)`，于是打出这么一行。属于**设计内的正常断开**，一个字都没错。

一次性解决：`log_message` 里把 `Request timed out` 和 `408` 直接吞掉。真正的 404 / 500 照旧会带着 `!` 报出来（已实测：`! code 404, message File not found`）。

---

## 阶段 15 · 播一遍 context

复习台多了一个按钮：`▶ 播一遍 context`。它跟「播一遍」看的是同一份筛选结果，只是每句都连带上下一句，凑成一组三句播出来——单句缺上下文的问题就没了。

实现上没造新机器：`startPL('context')` 在原有播放列表上做一次"扩窗"，把每个 `si` 变成 `si-1, si, si+1`（章首没有上句、章尾没有下句就少播一头，不跨章借句），用 `ch:si` 去重、按 章号 → 句号 排序，然后把这份展开后的列表交给原来的 `plGoto / plNext` 跑。所以：

- 句子挨得近时窗口会重叠，重叠的只播一次，不会来回倒；
- 整串仍是单向前进的，不需要额外记录"这组播到第几句"；
- 顶部播放条写「第 N/M 组」，M 是筛选出的句子数（13 个词条 → 13 组），不是展开后的总句数。

---

## 阶段 16 · 多来源三级目录（来源 → 书/课 → 章）

之前全站只挂着《哈利波特》第一本，路径全是写死的扁平结构。现在重构成三套下拉：**来源**（Harry Potter / Jeremy Howard / Karpathy）→ **书或课程** → **章**，换一套内容，注释、进度、SRS 卡片各走各的桶，互不串台。

目录约定（数据和音频镜像对齐）：

```
data/<来源>/<书>/      index.json · chNN.sentences.json · corrections.json · notes.json · srs.json · raw/ · transcript/
audio/<来源>/<书>/     chNN.mp3
```

- 注册表 `data/sources.json`：列来源、每本的 id 和它的 index；`bookId` 是两段 `来源/书`，同时当 localStorage 分桶键和接口的 `book` 参数。
- 前端：`loadSources → selectSource → buildBookSelect → selectBook`；切书时清播放队列、换 `HPStore` / `HPCards` 的 context，注释和位置按 `bookId` 前缀分桶。
- 服务端：`/api/notes`、`/api/srs` 都带 `?book=`，路径用正则 `^[a-z0-9][a-z0-9_-]*(/[a-z0-9][a-z0-9_-]*)?$` 挡 `..` 穿越，坏 book 返回 400。
- 公开仓库只留公版 Alice 样例；HP / Jeremy / Karpathy 的私人数据都被 `.gitignore` 挡住，不进公开仓库。
- HP 第二部的转写还是半成品，本轮保持旧扁平残留目录，没硬迁。

---

## 阶段 17 · 方向：从有声书走到「听 legend 讲概念」（待办，未实现）

这一阶段先只记方向，不动代码。

**动机**：不只想读有声书，还想听 Jeremy Howard、Karpathy 这些人本人怎么把一个概念讲清楚——直接看完整视频不方便，把他们的话摘出来、总结、拼成片段，更好带、更好复习。声音上以后可以做克隆，保留本人音色，既有最精华的问答，又还是他们自己的声音，听着更有共鸣。

**底座已经有了**：复习台、Anki 式卡片、卡片搜索都在。

**要补的功能**（待办清单）：

1. 素材扩到视频：视频拆成 MP3 + transcript，走和书一样的「来源 → 书/课 → 章」目录。
2. 新增「问」「答」两个标记：在某句按 `Q`（或动作菜单）设为问题开头，在回答结尾按 `1`（或菜单）设为回答结尾，这组问答收进 Anki；现有的生词 / 关键词 / phrase 标记方式保留不动。
3. 问答卡片进复习台、能被搜索：朗读复习读起点到终点这一段，不配上句下句；搜索问题和区间原文都能命中，点结果定位到起点。播完先停住，打分后才进下一张。

**卡型划分（P0 / P1）**：问答卡一条 `q:` 条目存同章区间坐标 `at:{ ch, si, siEnd }`，正面是问题一句话。P0 背面 = 起点到终点的原文；P1 再支持贴一段大白话总结，有总结就用总结、压掉原文。不做跨章问答，也不补区间前后 context。

目录架子已经按「来源可扩展」留好，加视频内容不用再重构结构。

---

## 阶段 18 · 第一份视频转写走通「raw → 句子文件」

第一份真实视频课程（Anki Hanzi Memory，16 分钟）按既定流水线进库：mp4 用 `mp4_to_mp3.sh` 抽出 `ch01.mp3`，Whisper 转写存进这套的 `raw/chapter1.json`，再由 `build_data.py` 把 181 个碎片粘成 154 句、写进 `ch01.sentences.json` 并登记进 `index.json`。

这一步验证了：视频来源和有声书走同一套目录、同一套句子坐标，前端三级下拉、按书分桶的注释与卡片都不用改。转写本身仍会漏标点，个别句子偏长（20 秒上下），属已知限制，复习时点词重听即可。

---

## 阶段 19 · 问答卡 P0：把跨多句的一问一答收进 Anki

在生词 / 词组卡之外加了第三种卡型——问答卡，针对视频里先提问、后回答、横跨好几句甚至好几分钟的片段。

- **标记**：正文里按 `Q`（或 ⌘/Ctrl 点句出菜单）把当前句标成问题开头，按 `1`（或菜单）标成回答结尾；两句分别挂「问」「答」标签，区间落进一张 `q:` 条目，坐标存 `at:{ ch, si, siEnd }`，只做同章。
- **卡片**：正面是一句话问题（留空就用起点句原文），P0 背面取起点到终点的原文；排程、打分、到期复习全复用现有 SRS。
- **播放**：「朗读回答」不离卡片、只放这段音频；「回到原文」关卡片、跳回正文定位起点再播这段；两者都播到终点句尾停住，不自动进下一张，打完 1–4 分才继续。朗读复习也纳入问答卡，读整段区间，不配上句下句；搜索问题和区间原文都能命中，点结果回到起点。
- **P1 留口**：条目里可选存一段大白话总结 Markdown；下一阶段把总结上背面，有总结就压掉原文。跨章问答、区间前后 context 不做。

---

## 阶段 20 · 第二份视频入库：Frontier Model 2026 Interview

Jeremy 的第二段视频（44 分 47 秒，596 个碎片）按同一套三级目录归位：带时间戳的原始转写存进 `raw/chapter1.json`，`build_data.py` 粘成 551 句写进 `ch01.sentences.json`，音频统一改名 `ch01.mp3`，并补上空的 `notes.json` / `corrections.json`，登记进 `sources.json`。新目录和 Anki 那段结构完全对齐，前端三级下拉、分桶注释与卡片都不用改。

---

## 阶段 21 · 第三份内容：Anki 入门手册 · 单人朗读问答版

76 问一问一答的单人朗读稿（80 分 27 秒，原始 1301 个碎片）也按同一套结构入库：`anki-guide-solo.mp3` 改名 `ch01.mp3`，`anki-guide-solo.json` 移进 `raw/chapter1.json`，补空的 `notes.json` / `corrections.json`，登记进 `sources.json` 的 jeremy 来源。

转写原本只到 01:17:50，但音频有 01:20:27。用 ffmpeg 分段测音量确认尾巴 157 秒是真的人声（-17.9 ~ -20.1 dB，非静音），再用 MacWhisper 的命令行 `mw transcribe` 补转 4668 秒之后这段，按词时间戳切回 52 句追加进 `raw/chapter1.json`（碎片 1301 → 1353）。重跑 `build_data.py` 得 1217 句，末句结束 4827.22 秒，与音频 4827.82 秒对齐，收尾落在 "The other half is in your hands."，是完整结尾。

至此 jeremy 名下四套内容结构完全一致：`index.json` + `chNN.sentences.json` + `notes.json` + `corrections.json` + `raw/`，三级下拉直接可读，注释、卡片进度按目录分桶互不串台。

---

## 阶段 22 · 第四套内容：Dragon Masters #6 · Flight of the Moon Dragon

这一本是整本一条 mp3（42:46）+ 一份带章节标记的转写，和前面几套「一段音频一章」不同，按书来处理：

- 命名统一：`audio/dragonMaster/book6/…` 和 `data/dragonMaster/book6/…` 里的长哈希文件名，收进 `dragonmaster/dm06/`，母本两个文件进 `raw/`（`full.mp3` + `full.json`）。
- 切章：转写里 15 处 `Chapter N` 标记当章边界，ffmpeg 按 `-ss 起点 -t 长度` 重编码出 `ch01–ch15.mp3`（24 kHz 单声道，和原音一致），每章碎片时间戳减去本章起点写成 `raw/chapterN.json`，逐章跑 `build_data.py`，共 775 句。
- 章名以朗读底稿为准（`book2voice/dragon_master/read_scripts/06`）：第 4 章原来没有标题，底稿是 `WATI, LOOK OUT!`，一并补上。
- 听错词：拿底稿逐词比对，登记 30 条进 `corrections.json`（Rory→Rori、Anna→Ana、Haru/Hiru/Hiro/Hero→Heru、Beau→Bo、Wadi/Waddy/Watty→Wati、Zara→Zera、Terek→Tarek、Worms→Worm、Dragonstone→Dragon Stone、Dragonmasters→Dragon Masters 等），套表后 163 句被改写、无残留；raw 和句子文件都不动。
- 注册：`sources.json` 新增来源 `dragonmaster`（书 `dragonmaster/dm06`），排在 HP 后面，两本都是整本书。

---

## 阶段 23 · DM #1（官方有声书）并入

`video_to_anki/library/bilibili/dm01-official/` 里的官方盘（1:01:40，192k 立体声，同一目录还有 248 MB 的 mp4）转出 mp3 + 转写后，按 `dm06` 的路子并入网站：

- 母本 `full.mp3` + `full.json` 进 `data/dragonmaster/dm01/raw/`，转写 964 碎片、16 处 `Chapter N` 标记。
- 按标记切 16 章（ch01 从 0 秒起，把开头的书名 / 出版信息一起算进第 1 章），重编码 44.1 kHz 立体声 128k，共 66 MB，`ch01–ch16.mp3`；每章碎片时间戳减本章起点后逐章跑 `build_data.py`，得 961 句。
- 章名照 `book2voice/dragon_master/read_scripts/01` 的底稿（`To the Castle!` … `Just the Beginning`）。
- 校正表 19 条：Rory→Rori、Anna→Ana、Beau→Bo、Capri/Kefri→Kepri、Brachen→Bracken、Worms→Worm、Dragonstone/dragon stone/dragon master 等一律按底稿大写分写；套表后 122 句被改写、无残留。
- 注册：`sources.json` 的 `dragonmaster` 名下两本并列，dm01 在前，标题标「官方版」。

---

## 阶段 24 · DM #5（The New Dragon Master）

`audio/dragonmaster/dm05/` 那条约 43:40 的整本朗读（`mai2-1flash-speed0-8-…`）和同名转写，按 dm06 的路子并入：

- 母本 `full.mp3` + `full.json` 进 `raw/`，转写 825 碎片、末句 43:39.64 与音频 43:39.98 对齐。
- 15 处 `Chapter N` 标记切 15 章（24 kHz 单声道 48k），逐章跑 `build_data.py`，共 821 句；章名照 `book2voice/dragon_master/read_scripts/05` 底稿。
- 校正 24 条：Rory→Rori、Anna→Ana、Beau→Bo、Zara→Zera、Wadi→Wati、Rowland→Roland、Haru→Heru、Wormsgum's→Worm's、Goodbye→Good-bye、Dragonstone/dragon stone/dragon master 等按底稿大写分写；套表后 147 句被改写、无残留。
- 注册进 `sources.json` 的 `dragonmaster`（dm01 / dm05 / dm06 三本并列）。
- 顺带把 `audio/` 与 `data/` 下的 `dragonMaster` 真正改名成小写 `dragonmaster`（macOS 大小写不敏感，之前 `mv A a` 实际没改成；现在两步 mv 才落地），避免将来放到大小写敏感的文件系统上路径对不上。

---

## 阶段 25 · Anki 入门问答 V2 并入（一个主题下三个版本段）

Jeremy 又录了一版更长的问答：一段切成两个音频（`…v2-part1` 45:08、`…v2-part2` 42:18），各自带一份转写。旧的那条 80:27 留着，于是同一个主题下有三段：

- `audio/jeremy/anki-guide-qa/ch01.mp3` = V1 旧版完整录音（原样不动）
- `ch02.mp3` = V2 上半，`ch03.mp3` = V2 下半（长哈希名改掉）
- 转写归到 `raw/chapter1–3.json`（chapter2/3 即 v2-part1/2 原文），逐段跑 `tools/build_data.py` 得 650 / 665 句，加上 ch01 的 1217 句
- `index.json` 三段标题：Version 1 · 旧版（完整录音）/ Version 2 上 · 上半部分 / Version 2 下 · 下半部分
- 三段都是 24 kHz 单声道 52k、时长与末句时间戳对齐；听接缝验过 part1 结尾那句是完整句（转写文件末尾丢标点，`corrections.json` 补一个句号），part2 从新问题起
- 结论：V2 与 V1 开头结尾同一句、V2 总共长约 7 分钟，属同稿加料重录

---

## 阶段 26 · 每章问答清单（开卡前的问答整理）+ Anki Guide QA 第 2 章全量 41 组

做卡之前先把每章「问题 → 回答」找出来、标起止、写一句中文提示与总结；这一轮不接复习队列、不生成卡片。

- **重断句 ch02**：V2 上半原来 650 句（问答交界被 ASR 并成一句）。拿英文朗读稿 82 个段落（41 问 × 问段 + 答段）和 `raw/chapter2.json` 741 碎片做词级对齐，逐段用 `build_data.merge` 重断句，得 **657 句**；`index.json` count 与 `sources.json` 备注同步改 657。
- **qa.json**：新增 `data/jeremy/anki-guide-qa/qa.json`，按章分组（`chapters["2"].items`），每条 `{id, si, siEnd, title, q, a}`。第 2 章 41 组全量落盘：`si/siEnd` = Q 段首句 → A 段末句（q01 0–11 … q41 634–656，题与题首尾严格相接），`title` 一句话中文提示、`q` 中文问题、`a` 中文大白话总结（Markdown，来源中文手册 Q1–Q41 对照 V2 脚本）。
- **前端 `js/qa.js`（新增）**：右侧 slide in/out 清单（按章渲染、底栏「问答清单 N」/ `W` 开合、悬停正文对应句亮起、点条目跳到起点句并开播）；正文起点挂「问」、终点挂「答」，点标签开编辑面板（底部 sheet，与词卡同套 Markdown 渲染，`⌘/Ctrl+回车` 渲染、`Esc` 关、输入自动防抖存盘、两下确认删除）；`Q` / `1` 标完一对起止句自动弹出新建草稿，点保存才进清单。快捷键 `W` 原为空闲键，与现键位表无冲突。
- **写盘**：`serve.py` 新增 `GET/POST /api/qa?book=`（同 notes / srs 的白名单、原子写、`.prev.json` 留上一版）；`js/app.js` 换书时读 `index.json.qa`（缺省 `data/<book>/qa.json`），换章通知清单；旧 `#qaPanel` 草稿 / notes `qa` 存卡流程退休（一个章只能一对且不持久）。
- **验收**：无头 Chrome + CDP 走通清单开合、点条跳句、点答标签开面板、Markdown 渲染（li/strong）、改标题自动写盘与保存按钮、删除两下确认、Q+→+1 新建 → 42 条 → 删除回 41 条；无控制台报错。`index.json` 增 `qa` 字段；README 增「十四、每章问答清单」。
- **待办**：ch01（V1）与 ch03（V2 下）还没标问答；`W` 键位待用户确认；面板编辑依赖重启过的新 `serve.py`（旧 8793 进程不认 `/api/qa`）。

---

## 阶段 27 · 问答聚焦模式（点一条问答 = 只读这一组，读完自动停）

在阶段 26 的「每章问答清单」之上，把「点一条就顺着读下去」改成专注一组问答的播放模式。仍不接复习队列、不生成卡片。

- **聚焦状态**：`js/app.js` 新增 `S.focus = { ch, from, to, title }`，清单 `HOOKS.jump(it)` 改传整条 item → `focusQa(it)`：跳到 `si` 句开播、套区间边界 `S.only = {from, to}`；读到 `siEnd` 句尾（提前 0.12s）自动暂停并提示「问答读完，自动停住 · ▶ 或 → 接着往下读」，不往下一题走；顶栏下方出现 `#qaFocusBar` 小横条「问答聚焦 · 标题（第 X–Y 句）· 读完自动停」+「继续往下读 ▶」+ ✕。
- **循环键覆盖**：`⟲`（`repeatCurrent`）与「循环 3 遍」（`loopSentence(3)`，含 `L` 键）在聚焦时都转给 `playFocus(1|3)`，整组问答重读 1 遍 / 连读 3 遍后停在终点句并留在聚焦里；未聚焦时行为不变（单句重读 / 本句连听 3 遍）。
- **退出聚焦，继续往下读**（三条路）：① 停在末尾按 `空格` / `▶` / `→` → `continueAfterFocus()` 跳到 `to+1` 开播；② 按 `Esc`（在关面板链条里排在关清单之后）→ `clearFocus()` 取消循环与边界，播放不停，从当前位置照常往下读；③ 点小横条「继续往下读 ▶」。中途按 `→` 在区间内走仍会读到终点句停住（`goTo` 聚焦内会重新套上边界）；`→` 越过终点句、或播放头兜底越过终点句 → 自动 `clearFocus({quiet:true})`。
- **其它清聚焦入口**：换章 / 换书 / 开复习台 / 定时播放 / 听读（`startTMR`、`startPL`、`startListen`、`openVariant`、`loadChapter`）。
- **顺手修**：单句边界停下时只有“停的是问答区间”才弹「问答读完」，点单词停一句不再误报；循环收尾只在带 `rangeTimes`（问答循环）时才报「这个问答循环 N 遍结束」。
- **验收**：无头 Chrome + CDP（8881 临时服务）实测：清单点 q03 → 聚焦条出现、从第 30 句播、区间内按 → 不退出；合成一条 2 句短问答 → 读完自动停（未往下走）、`⟲` 2.8s 重读一遍停、循环 3 遍 6.5s 三遍后停、停在末尾按空格 / 点「继续往下读」/ 越过尾句按 → 均退出聚焦并从下一句接着播、Esc 先关清单再退聚焦、非聚焦时「循环 3 遍」仍是「本句循环 3 遍」；`qa.json` 测试后复原为 41 条、无 `qa.prev.json` 残留、8881 已停；`node --check` 通过。
- **文档**：README 第十四节补「问答聚焦」条目与 `←/→/L/Esc` 说明。
- **待确认**：`W` 键位仍待用户点头；聚焦时点词卡播区间内单句会保留聚焦（播完该句即停，不扩成整组），如需改为直接退出聚焦再说。

---

## 阶段 28 · 聚焦小条可点开编辑 + 回答总结改成「一句话回答 + 展开说明」

在阶段 27 的问答聚焦模式上补两个细节：

- **聚焦小条可点编辑**：`#qaFocusText` 从 `<span>` 改成按钮（悬停有底色和删除线高亮），旁边加一个「✎ 编辑」按钮（`#qaFocusEdit`）；两者点击都调 `openFocusEditor()` → `HPQa.openEditor(S.focus.ch, S.focus.id)`。`S.focus` 多存一个 `id`；`HPQa` 新增 `changed(item)` 钩子，编辑面板里改标题时聚焦小条上的标题实时刷新（`onInput` / 保存新建都调）。小条浮在顶上，正文滚多远都能点。
- **回答总结两段式**：`qa.json` 每条改成 `a` = 一句话回答（卡片背面第一行、最精辟那一句，越短越好）+ `explain` = 展开说明（Markdown 分点，可选）。41 条全部重写：每条的 `a` 从原来的总结里提炼成一句话，`explain` 保留原来的解释要点并整理顺序（先解释这句话，再补整体背景）。`js/qa.js` 的 `normAnswer()` 兼容旧数据：只有多行 `a` 没有 `explain` 时，第一行去列表符和加粗记号当 `a`，其余挪进 `explain`。
- **编辑面板 / 渲染视图**：编辑面板「回答总结」拆成「一句话回答」（单行 `#qaCore`，加粗、自动压成一行）和「展开说明」（`#qaExplain` 多行）；渲染视图最上面单独放大加粗显示一句话回答（`#qaViewCore`，17px/700），展开说明按 Markdown 列表排在下面（为空时隐藏）。
- **验收**：无头 Chrome + CDP（8881 临时服务）：清单点 q01 → 聚焦小条出现；点小条文字 → 编辑面板打开且字段正确（`a=它是闹钟，不是老师。`、`explain` 3 条）；点「渲染 Markdown」→ 一句话回答单独显示、展开说明 3 个 li、核心改字后展开清空即隐藏；改标题 → 小条标题实时同步；Esc 关面板聚焦仍在；点「✎ 编辑」能再次打开；磁盘 `qa.json` 同步写入；测试后把 `qa.json` 复原成 41 条干净版、无 `qa.prev.json`、8881 已停；`node --check js/app.js`、`js/qa.js` 通过。
- **文档**：README 第十四节更新 JSON 示例、`a/explain` 字段说明、编辑面板字段与聚焦小条点击说明。
- **待办**：ch01 / ch03 还没标问答；`W` 键位待确认。

---

## 阶段 29 · 两个目录改名，彻底分开：开发版 `echo_read` vs 公开镜像 `echo_read_public`

之前本地开发目录叫 `hp_english_learning`、公开镜像叫 `~/Desktop/echo-read`，一个跟应用名 EchoRead 对不上，另一个和开发版只差一个下划线/短横，人和 AI 都容易混。统一改名：

- `~/Desktop/bpl_web_apps/hp_english_learning` → `~/Desktop/bpl_web_apps/echo_read`（开发版 / ground truth / 8793 服务根目录；和 `health_butler`、`video_to_anki` 一样 snake_case）
- `~/Desktop/echo-read` → `~/Desktop/echo_read_public`（公开镜像，GitHub 仓库与 Pages 地址仍是 `EmbraceLife/echo-read`，git remote 不变）
- 同步更新的引用：`video_to_anki/serve.py` 的 `READER`（第 4 步登记落点，不改必坏）、`video_to_anki/{index.html,frames.html,README.md,prompts/…}` 说明、`advent_of_code/review.html` 及 dist 副本的 FSRS 同源注释、`echo_read/{serve.py,start.sh,sync_public.sh,README.md}`、公开镜像 `start.sh` 默认 `PUBLIC`、`echo_read_public/PROGRESS_LOG.md`。
- 本地 README 第十六节补了「两个目录的名字对照」表：`bpl_web_apps/echo_read` = 开发版（全部私人数据，8793 跑它）；`~/Desktop/echo_read_public` = 公开镜像（白名单代码 + sample）。
- 验证：`video_to_anki` 导入后 `READER` 指向 `…/echo_read` 且存在；8793 从新目录重启（`python3 serve.py 8793 .`），`/`、`qa.json`、`ch02.sentences.json`、`/api/qa` 全 200；`bash sync_public.sh --check` 默认 `PUBLIC` 能解析到 `~/Desktop/echo_read_public`；`bash -n`、`py_compile` 通过。依赖端口而非目录的 localStorage（注释 / 设置 / 问答备份）不受影响。

---

## 阶段 30 · 粘贴生成（文字 → Edge TTS → MP3 + 句级时间轴，一键边听边看）

在 EchoRead 里新增一条轻量链路：把豆包回答 / 任何文字粘进来，一键生成 MP3 和逐句时间轴，立刻用现有播放器边听边看，不用先 MP3、再转写、再登记。仍不接复习队列、不生成卡片。

- **验证前提**：`voice_sprout/tts_app` 用的 py312 环境里已有 `edge-tts 7.4.2`；实测 `boundary="SentenceBoundary"` 时中文/英文都直接返回每句原文 + 起止秒（与 MP3 同一次 WebSocket 合成，不用 Whisper），音频时长与末句 end 对齐；实测 212 字 → 41.8 秒音频耗时约 7 秒（约 6 倍速）。注意：客户端在本地且免费，但合成必须联网（微软朗读服务）。
- **后端**：新增 `tools/paste_tts.py`（清洗 Markdown → Edge TTS SentenceBoundary 合成 → 归一化时间轴：相邻句首尾相接、末句对齐 `probe_duration` → 写 `audio/drafts/<时间戳>.mp3`、`data/drafts/<时间戳>/ch01.sentences.json` + `index.json`；stdout 输出结果 JSON；网络错误给明确中文提示）。`serve.py` 新增 `POST /api/paste`（白名单音色 auto/中 3 英 3、语速 0.5–1.5、清洗前上限 3 万字；子进程跑 py312 `tools/paste_tts.py`，成功后才登记 `data/sources.json` 的 `drafts` 来源「我的粘贴」，最新草稿排最前）与 `POST /api/paste-delete`（只允许删 `drafts/` 草稿：清目录 + MP3 + 移除登记，删空后连 `drafts` 来源一起移除）。
- **前端**：底栏「问答清单」旁新增「📋 粘贴生成」按钮 → 底部弹窗 `#pasteSheet`：文本框、可选标题、音色下拉（自动 / 中文晓晓·云希·晓伊 / 英文 Aria·Guy·Emma）、语速（0.8–1.2）、「▶ 生成并朗读」；`⌘/Ctrl+回车` 提交，`Esc` 关闭，合成中按钮禁用并显示「已用 N 秒」；成功后清空输入、关窗、刷新 `sources.json`、自动切到「我的粘贴」新草稿（`openVariant` 支持透传 `play`，从第 0 句开始播并高亮）。弹窗里列出已有草稿：「▶ 打开」「删除」（两段确认）。`*.github.io` 上自动隐藏按钮（公开版没有本地 API）。
- **验收**：py_compile / node --check 通过；curl 测 `/api/paste` 中文 Markdown（标题自动取第一行、5 句、时间轴连续、音频 200）、空文本 400、删非 drafts 400、删除草稿恢复 sources 一致；无头 Chrome + CDP（8891 临时服务）实测：点按钮开面板 → 贴中文 Markdown → 生成中状态/按钮禁用 → 自动切 drafts 新书并播放高亮 → `→` 跳句高亮跟着走 → 草稿列表 2 条 → Esc 关窗 → 删除两段确认；二次验收英文 + Guy 音色 + 1.1x 生成、切走再点「打开」回草稿、删最后一条后回退 `hp/book1`、`drafts` 来源消失且无残留文件；测试后 `sources.json` 复原、临时服务与无头 Chrome 已停；8793 已重启并从正式端口验证一次生成+删除。
- **文档 / 同步**：`README.md` 新增第十七节「粘贴生成」；`sync_public.sh` 自检列表加上 `audio/drafts`、`data/drafts`（白名单外，草稿不会进公开仓库）。公开镜像代码尚未 sync / commit / push。

---

## 阶段 31 · 草稿删除更好找 + 长中文句 / 长 URL 不再横向溢出

- **底栏上下文删除按钮**：打开任意一条「我的粘贴」草稿时，底栏「📋 粘贴生成」旁自动出现「🗑 删除这条草稿」（`#draftDelBtn`，只在 `S.book` 以 `drafts/` 开头时显示；切回普通书即隐藏）；点击两段确认（再点一次确认删除），走同一个 `/api/paste-delete`，删完自动切到下一条草稿或回退首个来源；粘贴弹窗里的草稿列表删除保留。
- **溢出原因**：`js/text.js` 的 `tokenize()` 只按 `\s+` 切词，没空格的一整段中文是一个 token；`css/style.css` 的 `.tok` 原来是 `display:inline-block; white-space:nowrap; word-break:keep-all`，这个整体宽过屏幕时不折行，被 `#stage{overflow:hidden}` 裁掉，看起来就是文字向右冲出屏幕。英文书每句有空格、token 短，所以只在粘贴中文长句 / 长 URL 时偶发。
- **修复**：`.tok` 改成 `display:inline; white-space:normal; word-break:break-word; overflow-wrap:anywhere`（允许中文自然换行、超长英文/URL 任意断行）；`.line` 加 `overflow-wrap:anywhere; word-break:break-word; max-width:100%`；`fitFont()` 缩小字号的循环同时检查 `scrollWidth > clientWidth` 兜底。
- **验收**：无头 Chrome（1440px 宽）加载含 100+ 字无空格中文串 + 超长 URL 的草稿：长中文 token 折成 4 行，`#stage.scrollWidth == clientWidth == 1440`、`body.scrollWidth == innerWidth`、所有 `.tok` 右边界都在舞台内；底栏删除按钮在草稿页显示、点一下变「再点一次确认删除」、再点删除后回退到上一条草稿并复位；普通 `hp/book1` 页按钮隐藏且横向溢出为 0；测试草稿已删、用户原有草稿 `drafts/20261226-192031` 保留、`sources.json` 复原；临时服务与无头 Chrome 已停，8793 正常。
- **文档**：README 第十七节更新删除与长句折行说明。

---

## 阶段 32 · 左侧句子迷你地图（当前章进度尺）

- 在正文区最左侧新增 `#miniMap`：当前章节每句一条小短横，全部按朗读顺序均匀铺满舞台高度；已读/未读统一暗色微亮，当前句用主题强调色并加宽加高，一眼看出读到哪、还剩多少。
- 播放自动换句、点 ◀ / ▶、键盘 `← →` 与新增的 `↑ ↓`、点正文句、问答跳句，都会同步移动高亮；点击任意短横直接跳到那一句。
- 句子很多时自动压缩短横与间距（保持 slot / 高度比例），不滚动、不溢出；切换书/草稿/章节时整条重建并隐藏加载中的旧图，窗口尺寸变化自动重排。
- 验收：无头 Chrome 1440×900，第一章 395 句、第二章 274 句：`#miniMap` 与 `#stage` 对齐、无越界、无横向滚动；点击第 6 句 / 最后一句、方向键四向、切换章节均同步正确；截图确认浅色与深色主题下高亮短横清晰可见。
- 同步更新 README「三、屏幕上的文字」和键盘方向键说明。

---

## 阶段 33 · DeepSeek 自动分节：给「本章问答」自动生成可点击目录

- **入口**：右侧「本章问答」顶部新增自动分节按钮。本章问答为空时显示「✨ 自动分节（DeepSeek）」，点击直接请求；已有问答时显示「♻ 重新自动分节」，点击先弹二次确认（写清将覆盖多少条、不可恢复），取消不动、确认后才带 `force:true` 覆盖。Jeremy 等手动问答章节同样适用。
- **后端**：`serve.py` 新增 `GET/POST /api/llm-config`（Key 存本机 `data/llm_config.json`，权限 600，写入走临时文件原子替换，不回传明文 Key）与 `POST /api/auto-sections`。把本章逐句编号文本发给 DeepSeek（默认 `https://api.deepseek.com`、`deepseek-flash`，`response_format: json_object`，400 时去掉它重试一次），返回 `{"sections":[{"title","start"}]}` 后做校验、排序、去重、首节固定从第 1 句起，自动补 `siEnd` 和 `id`，存成 `kind:"toc"` 的 items；已有问答且无 `force` 返回 409，无 Key 返回 `no_key`，DeepSeek 出错返回 502 且不写坏原 `qa.json`。
- **前端**：`js/qa.js` 保留 `toc` 类型、自动按钮按条数切换文案、二次确认弹窗、自动小节不进正文「问/答」标签、点条目复用原有 `focusQa` 聚焦（读完本节自动停、重读/循环 3 遍只针对本节）；`followSentence` 让播放进入新小节时右侧目录高亮跟随；标题可在编辑面板里改。`js/app.js` 粘贴生成成功后先切新草稿开播、后台请求自动分节，分好回填本章问答；⚙ 设置新增 DeepSeek Key / 模型配置。
- **验证**：`python3 -m py_compile serve.py`、`node --check js/app.js` / `js/qa.js` 通过；本地 mock DeepSeek + 无头 Chrome 测通：空问答直接分节、已有问答先确认/取消不请求/确认后覆盖、点击小节跳转开播、方向键跨节目录高亮跟随、设置读写 Key；另以真实 DeepSeek 跑通 39 句草稿分出 7 节；粘贴流程模拟（延后 3 秒返回分节）实测 0.26 秒先开播、3.06 秒目录回填。
- **安全 / 同步**：`data/llm_config.json` 已加入 `sync_public.sh` 敏感自检；`js/qa.js` 加入公开代码白名单。测试全部在 `/tmp` 副本，真实草稿和 `qa.json` 未改；8793 已重启加载新服务。


---

## 阶段 34 · 自动分节升级：多服务商 / 多模型可选、默认 Qwen3.7-Flash、失败自动兜底 + 用量费用账本

- **默认与兜底**：新增多服务商配置，默认主模型改为最便宜的**阿里云百炼 Qwen3.7-Flash**；失败时按 `Qwen3.7-Flash → Qwen3.8-Flash → GLM-5.3-Flash（百炼）→ DeepSeek 4.1 Flash → 文心 5.5 Flash Preview（百度千帆）` 自动切换，没填 Key 的跳过；可关「失败自动换模型」。不再把 DeepSeek 作为默认首选。
- **接入服务商**：阿里云百炼（DashScope compatible-mode）一个 Key 同时支持 Qwen3.7-Flash、Qwen3.8-Flash、`ZHIPU/GLM-5.3-Flash`；DeepSeek 保留；新增百度千帆（`https://qianfan.baidubce.com/v2`，`ernie-5.5-flash-preview`，需单独千帆 Key）。实测百炼 Qwen3.7/3.8 可调通；GLM-5.3-Flash 当前账号返回「产品未开通」，代码给出友好提示并自动跳下一个模型；百度千帆留好输入框，等填入 Key 后可用。
- **后端**：`serve.py` 把写死的 `deepseek_sections()` 重写为通用 `_call_one_model` + `sections_with_fallback`，按服务商构造 payload（DeepSeek `thinking:disabled`、Qwen `enable_thinking:false`、`response_format:json_object`），支持模型返回格式校验、400 去 `response_format` 重试、错误友好化；`POST /api/auto-sections` 响应新增 `provider / model / model_label / usage / attempts / fallback_used`；`GET/POST /api/llm-config` 升级为多服务商结构并兼容旧 DeepSeek 配置；新增 `GET /api/usage?days=30`。
- **用量账本**：仿健康管家，每次模型调用（成功/失败都记）写入本机 `data/usage/YYYY-MM-DD.jsonl`：服务商、模型、prompt/completion/total tokens、缓存命中/未命中 token、命中率、实际单价、估算费用（人民币）、耗时、失败原因、book/chapter/attempt。价格：百炼 Qwen3.7 阶梯（≤32K 0.2/0.8/缓存 0.04；≤256K 0.6/2.4/0.12；≤1M 1.2/4.8/0.24），Qwen3.8 0.8/2.7/0.1，GLM 0.8/2.8/0.23；DeepSeek 2.0/8.0/0.04 高峰原价其余半价；百度 2.0/8.0/0.2 每天 8–22 点原价其余半价（单位：元/百万 token）。
- **前端**：⚙ 设置区改为多模型下拉 + 「失败自动换模型」开关 + 阿里云百炼/DeepSeek/百度千帆三个 Key 输入框（只显示尾号提示，留空保留旧 Key）+ 用量面板（今天/本周/本月/累计四张卡片 + 最近 10 次调用明细：模型、成功/失败、tokens、缓存命中率、费用、耗时、失败原因 + 刷新按钮）。自动分节按钮统一叫「✨ 自动分节 / ♻ 重新自动分节」；成功回执显示实际模型、tokens、缓存命中率、估算费用，降级时明确提示哪个模型没成、已自动换成哪个；重新分节二次确认文案同步改为「AI 模型」。
- **验证**：`py_compile` / `node --check` 通过；临时副本 `/tmp/echo_test_multi` + 8892 + 无头 Chrome 实测：默认 Qwen3.7-Flash 对 39 句草稿分出 7 节（1312 输入 + 149 输出 tokens，费用 ¥0.000382，2.06s），ledger 写入 1 条；GLM 作主模型时自动降级到 Qwen3.7-Flash，ledger 记 1 条 GLM 未开通失败（¥0）+ 1 条 Qwen 成功，前端状态和 toast 都显示降级来源；「重新自动分节」先弹确认、取消不动、确认后覆盖；设置下拉 5 个模型、Key 状态尾号、用量卡片和最近明细渲染正常，UI 切到 Qwen3.8 保存再切回 Qwen3.7 生效，无 JS 异常。真实草稿与 `qa.json` 未改；测试后临时服务/无头 Chrome 清理。
- **真实配置 / 同步**：EchoRead 自己的 `data/llm_config.json` 迁移为新结构（`active=qwen3.7-flash`，`auto_fallback=true`，百炼 Key 由健康管家复制一份、DeepSeek Key 保留，权限 600，不打印明文）；`sync_public.sh` 自检新增 `data/usage`，README 同步更新；公开仓库已同步、提交、推送到 `EmbraceLife/echo-read`；8793 已重启加载新 `serve.py`。


---

## 阶段 35 · 去掉百度千帆，接入小米 MiMo 2.6 Flash（失败兜底排在 DeepSeek 之前）

- **服务商调整**：设置面板、后端预设、README 里的百度千帆 Key / 文心 5.5 Flash Preview 全部移除；`data/llm_config.json` 里的 `baidu` 字段清理掉。
- **新增小米 MiMo**：接入 `https://api.xiaomimimo.com/v1`，模型 `mimo-v2.6-flash`（界面名「MiMo 2.6 Flash」），Key 独立存 EchoRead 自己的 `data/llm_config.json`（从健康管家复制一份，权限 600，不打印明文）；设置面板新增「小米 MiMo Key」输入框与尾号状态；价格按 MiMo 固定价：输入 ¥1.0 / 输出 ¥2.0 / 缓存命中 ¥0.02（元/百万 token），请求带 `thinking: disabled`、`temperature: 0.3`、`response_format: json_object`。
- **兜底顺序**：`Qwen3.7-Flash → Qwen3.8-Flash → GLM-5.3-Flash（百炼）→ MiMo 2.6 Flash → DeepSeek 4.1 Flash`；默认主模型仍是阿里云百炼 Qwen3.7-Flash，DeepSeek 排在 MiMo 之后。
- **验证**：临时副本用真实 MiMo Key 直接分节 92 句草稿成功分出 11 节（3047 输入 + 140 输出 = 3187 tokens，估算 ¥0.003327，约 2.95 秒），用量账本记录成功；故意把百炼和 DeepSeek 的 Key 改成无效值后，系统依次尝试 Qwen3.7/Qwen3.8/GLM（均 401），第 4 个自动切到 MiMo 成功分出 5 节，账本记 3 条失败 + 1 条成功，证明 MiMo 已进入兜底链；配置接口返回 5 个模型、无百度；`py_compile` / `node --check` 通过。
- **真实配置 / 同步**：真实 `data/llm_config.json` 已移除 baidu、加入 mimo（Key 有效，权限 600），主模型保持 Qwen3.7-Flash、失败自动换模型开启，8793 已重启；公开仓库同步、提交并推送。


---

## 阶段 36 · 粘贴生成账单：句数、时长、模型、token、费用和用时一眼看全

- **提示升级**：生成成功先提示「N 句 · 音频时长 · 合成用时｜Edge TTS 免费（0 token · ¥0）｜后台自动分节中…」；自动分节完成后合并提示「全部好了：N 句 · 时长 · 全程用时｜Edge TTS：0 token · ¥0｜分节模型：tokens · 缓存命中率 · 费用」。自动分节没配 Key / 失败时，账单写原因并标 0 token · ¥0，不冒充成功。
- **持久账单**：粘贴弹窗新增「🧾 最近一次生成账单」，关闭再打开也能看到：音频句数、时长、合成用时；配音 + 时间轴写 Edge TTS 音色与「0 token · ¥0（免费）」；自动分节写实际模型名、总 tokens、缓存命中率、估算费用、分节用时和全程用时。
- **口径说明**：MP3 和逐句时间轴由 Edge TTS 的 SentenceBoundary 直接产出，不经过转写模型、不烧 token、不收费；真正计费的是随后后台跑的自动分节模型，账单把两段分开写清楚。
- **验证**：`node --check js/app.js`、`python3 -m py_compile serve.py` 通过；无头 Chrome 实测粘贴两句话走完整流程：音频 2 句 / 0:07 / 合成 5 秒，自动分节 Qwen3.7-Flash 379 tokens / 缓存命中 0% / ¥0.000085 / 1 秒，全程 6 秒，弹窗账单和 toast 均正确显示；测试草稿已清理。
- **同步**：本地 README 已补「生成账单」说明；公开仓库同步 `index.html`、`css/style.css`、`js/app.js`。

---

## 阶段 37 · 接入 Qwen 3.1 TTS Flash：双 TTS 引擎 + Edge 失败自动兜底

- **双引擎**：粘贴弹窗新增「语音引擎」三选一：`自动（Edge 优先，失败转 Qwen）`、`Edge TTS（免费）`、`Qwen 3.1 TTS Flash（百炼）`；切换引擎时音色列表同步切换。自动模式先用 Edge，遇到 `TimeoutError`、WebSocket 断开、没返回音频/时间戳等任意失败就自动切 Qwen，回执明确写「Edge TTS 失败，已改用 Qwen 3.1 TTS Flash（原因）」。
- **Qwen 接入**：`tools/paste_tts.py` 新增 `--engine` 和 Qwen 流式 SSE 客户端（`X-DashScope-SSE: enable`、`word_timestamp_enabled: true`、`format: mp3`、24kHz）。从 `sentence-synthesis` 拼 Base64 音频，从 `sentence.words[]` 收字级 `text/begin_time/end_time`。Qwen 的 `sentence` 事件约 120 字一块，不是句号级句子；脚本按中英文句末标点/换行切原文，把每个原文句子映射到字级时间戳（数字/符号归一化导致字数不同时按字位等比例兜底），相邻句首尾相接、末句对齐 ffprobe 真实时长，写入与 Edge 完全相同的 `ch01.sentences.json` / `index.json`。
- **音色**：新增 6 个实测支持时间戳的 Qwen 音色：龙颜（女）、叶清禾（女）、龙泽（男）、龙安朗（男）、Ava（英文女）、Brian（英文男）。自动兜底按所选 Edge 音色挑相近 Qwen 音色（晓晓→龙颜、云希→龙泽，英文同理；`auto` 按正文语言选）。
- **配置与计费**：Qwen TTS 复用 `data/llm_config.json` 里的百炼 Key；设置面板新增可选「百炼业务空间 ID」（留空走北京通用端点，已实测可用；填了走 `{WorkspaceId}.cn-beijing.maas.aliyuncs.com`）。按北京价估算：输入 ¥1.5 / 输出 ¥12（元/百万 token），成功后记入 `data/usage/YYYY-MM-DD.jsonl`（`purpose:"tts"`、模型 `qwen-audio-3.1-tts-flash`、输入/输出/total tokens、估算费用、耗时）；设置里的用量面板能看到。
- **账单与提示**：粘贴账单新增实际 TTS 引擎：Edge 显示 `0 token · ¥0（免费）`；Qwen 显示模型、音色、总 tokens（输入/输出）、估算费用；自动兜底多一行原因。生成成功 toast 与分节完成合并 toast 都改用实际 TTS 账单；`sources.json` 草稿备注也写实际引擎（如「Qwen 3.1 TTS Flash 粘贴生成 · N 句 · M:SS」）。
- **验证**：`py_compile serve.py`、`py_compile tools/paste_tts.py`、`node --check js/app.js` 通过；直接调用 Qwen 流式接口实测 6 个音色均返回字级时间戳；`/api/paste` 实测 `engine=qwen` 成功（2 句 / 114 tokens / ¥0.000969；4 句 / 0:06），用量账本写入成功；模拟 Edge `TimeoutError` 实测自动切 Qwen 并返回 `fallback_from:"edge"`；无头 Chrome 实测引擎/音色联动、Qwen 粘贴账单（82 tokens / ¥0.0007 / 自动分节 371 tokens）、兜底账单文案、设置里的业务空间 ID 输入与校验；测试草稿和测试用量记录均已清理。
- **同步**：本地 README 第十七节更新；公开仓库同步 `serve.py`、`tools/paste_tts.py`、`index.html`、`css/style.css`、`js/app.js` 和本日志。

---

## 阶段 38 · Qwen 词级高亮：当前句铺底，正在读的词再亮一块

- **问题**：Qwen 3.1 TTS Flash 返回的是字级/词级时间戳，之前聚合成句级后，跨句的合并 token（如 `。短`）整块归给下一句，下一句 `start` 取了包含上一句句号的时间，导致「音频还在读上一句，高亮已经跳到下一句」。
- **后端 `tools/paste_tts.py`**：重写 `build_sentences_from_words()`：双指针扫描词条与原文句子区间，跨句 token 按字符比例拆开（句号时间归上一句，下一字归下一句）；新增 `_map_chunks_to_chars()` 把数字/符号归一化后的时间块按比例映射回原文字符，每句输出 `words:[{start,end,c0,c1}]`（`c0/c1` 为原句字符下标），句子 `start/end` 取首词开始/末词结束；无词句用前后邻居兜底。`segments` 保留 `words`，Edge 段不写。Qwen 来源文案改为「Qwen 3.1 TTS Flash · 粘贴生成（词级时间戳同步）」。
- **前端 `js/app.js`**：新增 `prepareWords(doc)`，校验并把整章词条摊平成按时间排序的 `S.words`；只有整章每句都有有效 `words` 才启用词级模式，缺一句就全部退回句子级。播放时 `updateAll()` 先用 `wordAt(currentTime)` 找当前词，再由当前词反推当前句，避免提前跳句；只有当前句变化才重绘窗口，词变化只更新 `.word.cur`。`buildLine()` 在原 `.tok` 内按 `c0/c1` 嵌套 `.word[data-w]`，不破坏点词注释/词组复习/问答跳句；一屏仍 4 句。跳句时重置 `S.wi`，待跳转提前量结束后再接管词高亮。顺带修复换书/换草稿时 `loadCorrections()` 先清空上一本校正表，避免替换规则误套到草稿上。
- **样式与设置**：`css/style.css` 新增 `.word` / `.word.cur`：当前句保持原有浅底+左竖条，当前词叠一层荧光黄圆角色块，不改字重避免抖动。`index.html` 设置面板新增「词级高亮（Qwen 字级时间戳）」开关（`#setWordHi`，默认开；localStorage `wordHi`），关掉后句子仍按词级时间轴走、不跳句，只是不显示词色块。Edge 章节和没有 `words` 的旧 Qwen 草稿自动退回句子级高亮。
- **验证**：合成单元用例覆盖中文跨句 token `'好了。下'`、英文 `Dr. Smith...`、数字归一化 `3.14`、长混合文本全覆盖/时间单调；`normalize_sentences()` 后仍保留 `words`。真实 Qwen（5 句、10.06s、172 tokens）与 `/api/paste?engine=qwen`（6 句、16.46s、284 tokens）每句均带 `words` 且覆盖原句。无头 Chrome 真实草稿播放 15.5 秒采 89 帧：除开头 0.5 秒跳句等待期外 0 个真实不一致，4 个边界帧均滞后 <0.16s；取消/重勾 `#setWordHi` 词色块立即开/关；旧 Qwen 草稿与 Edge 草稿 `words=0`、正常句子级、0 JS 异常。测试草稿、测试用量记录、`sources.prev.json` 和临时 Chrome 已清理。
- **文档 / 同步**：`README.md` 第十七节补「词级高亮（Qwen 草稿专属）」与限制说明；公开仓库同步 `js/app.js` 和本日志并推送。

---

## 阶段 39 · API 费用顶栏 + 费用面板 + 粘贴卡片（问答）模式

- **顶栏今日费用**：主页面顶栏新增「今日 ¥…」按钮（`#costBtn / #costToday`，公开镜像隐藏），启动时和每次 `hp-usage` 事件后刷新；点一下开关「API 费用」底部面板（`#costSheet`）。TTS 合成成功后也会先 `emitUsageChanged()`，不等后台自动分节回来就把新费用计入顶栏。
- **费用面板**：`GET /api/usage` 的 `usage_summary()` 扩展 `avg`（`first_date/last_date/calendar_days/active_days/daily_cny/active_daily_cny`）、`by_model_all`（含服务商、模型、调用次数、tokens、累计费用、用途）、`today.by_purpose`（自动分节 / 配音合成）和 `updated_at`；原来的 `today/week/month/all/by_model/recent` 保持不变。面板三张卡：① 从开始到现在总花费 + 调用次数/起算日/活跃天数；② 每天平均（累计 ÷ 自首次使用到今天的日历天数，含无调用日；活跃天数不同时另写活跃日均）；③ 今日累计（按用途拆分）。下方「各模型总费用」逐行列出模型、服务商、调用次数、tokens、占比条和费用。全部用 `textContent` 拼 DOM，不拼 HTML 字符串。设置面板用量区新增「查看完整 API 费用」入口；公开镜像自动隐藏顶栏费用与粘贴按钮。
- **粘贴卡片（问答）模式**：`tools/paste_tts.py` 新增 `--mode {text,cards}`（默认 text）和 `parse_qa_cards()`，支持 `Q:/A:`、`问：/答：`、`问题：/答案：`、`Front:/Back:`（含加粗/列表/编号前缀）、`## 问题 + 下一段答案`、整行加粗问题；每张卡必须有答案。`_spoken_card_block()` 按「问题一行、答案一行」生成朗读稿，不在文字里加「问：/答：」前缀（前端问答模板已自动挂「问」「答」标签，避免屏幕出现「问 问：…」）；`_map_cards_to_sentences()` 在本地断句与 TTS 断句一致时按句数分配，不一致时按清洗后字符比例分配，返回首尾相接不重不漏的 `si/siEnd`。每张卡写进 `data/drafts/<时间戳>/qa.json`（普通问答条目 `id/si/siEnd/title/q/a/explain`，多行答案拆成一句话回答 + 展开说明），`index.json` 写 `mode:"cards"` 和 `qa` 路径，`ch01.sentences.json` 的 `meta.paste_mode/qa_count` 同步；`serve.py` 接受 `mode`、登记备注写成「… 问答卡片 · N 问 · M 句 · M:SS」，卡片模式不请求自动分节。
- **前端粘贴弹窗**：新增模式切换按钮「📄 普通文本」「🃏 粘贴卡片（问答）」，切换时同步改说明、格式提示、placeholder 与生成按钮文案（`▶ 生成并朗读` / `▶ 生成问答朗读`）；提交 payload 带 `mode`。卡片模式生成成功 toast 写「N 张问答卡 · M 句 · 时长 · 合成用时｜TTS 账单｜本章问答已生成 N 个按钮」，账单写「问答目录：N 张卡已生成本章问答按钮（本地解析 · 0 token · ¥0）」，随后自动打开右侧本章问答；普通文本模式流程不变。解析不到卡片时后端直接返回格式说明，前端原位红字提示、不调用 TTS、不产生费用。
- **验证**：单元验证了 5 种问答卡片写法的解析（加粗 Q/A、中文问/答、编号、标题+答案、英文 Q/A、多行答案）；Edge 临时目录合成 3 卡 6 句通过；`/api/paste mode=cards` 通过；无头 Chrome 验证顶栏显示「今日 ¥0.182」、费用面板三卡（累计 ¥0.188 / 14 次、日均 ¥0.094/天、今日 ¥0.182 / 7 次含自动分节 ¥0.0047 + 配音 ¥0.178）和两模型明细（Qwen 3.1 TTS Flash ¥0.178 占 94.5%、通义千问 3.7 Flash ¥0.010 占 5.5%）；UI 生成 2 张卡草稿（5 句、问答 2 条），正文只显示一次「问」「答」标签，点第 2 个目录按钮跳到第 4–5 句并聚焦；无效卡片输入显示格式错误且按钮恢复；设置面板的「查看完整 API 费用」可开面板；0 JS 异常。测试草稿、临时文件、无头 Chrome 和 `sources.prev.json` 已清理；README 第十七节和费用说明已更新。

---

## 阶段 40 · 粘贴生成「AI 自动整理」+ 问答卡自动进入复习队列

- **任意格式先整理再合成**：粘贴弹窗新增「✨ AI 自动整理格式」勾选框（默认勾选）。`serve.py` 的 `_handle_paste` 在调用 `paste_tts.py` 之前，先通过 `normalize_paste_with_fallback()` 调用模型（默认百炼 `qwen3.7-flash`，沿用主模型 → 备选模型失败兜底）把输入改写成标准格式：普通文本输出 `{"title","text"}`（首行「标题：…」，去掉 Markdown/表格/围栏/列表符号，改短段落并保留命令与数字）；问答卡片输出 `{"title","cards":[{"q","a"}]}`（已有问答逐张保留清洗，非问答按知识点拆卡），服务端再拼成标准「问题：… / 答案：…」文本交给 `paste_tts.py`。整理后的最终文本另存 `data/drafts/<slug>/normalized.txt`。
- **费用与容错**：整理调用以 `purpose:"normalize"` 记入 `data/usage/YYYY-MM-DD.jsonl`（模型、输入/输出 tokens、费用、耗时），费用面板用途明细增加「格式整理」；粘贴账单和 toast 都单列格式整理费用。若整理成功但 TTS 失败，报错附带已产生的整理费用并刷新今日费用；整理全失败或没配 Key 时在 TTS 之前停下并提示，可取消勾选按原格式生成（0 token）。
- **问答卡 → Anki 复习卡**：`js/qa.js` 新增 `cardItems()`（导出所有非 `kind:"toc"` 问答）并在数据变化后通知卡片刷新，`js/cards.js` 的 `buildPool()` 把每张问答卡加入卡池（`qa:<章号>:<条目 id>#qa`，正面 `q`，背面「回答 + 展开」，为空才退回区间原文），复用现有 FSRS 排程、每日新卡上限、revlog、朗读复习；`HPCards.refresh()` 让顶栏「待复习 N」即时更新。自动分节目录 `kind:"toc"` 仍只当目录、不进队列。
- **前端交互**：粘贴弹窗新增 `#pasteNormalize` 勾选框与动态说明/placeholder/按钮文案（`✨ 整理并生成`、`✨ 整理并生成问答朗读`），切换模式或勾选状态即时更新；`pasteTick` 显示「AI 正在整理格式 → …」；卡片模式生成 toast/账单写「自动进入待复习卡片队列」，普通文本仍随后台自动分节生成目录。
- **验证**：`py_compile serve.py`、`node --check js/app.js js/qa.js js/cards.js` 通过；真实百炼 Qwen3.7-Flash 直接调用验证文本/卡片两种整理；`/api/paste` 实测 AI 整理 + Edge TTS（卡片：2 卡 4 句，¥0.000143；文本：6 句，¥0.000178）并验证自动分节（3 节，Qwen3.7-Flash）。无头 Chrome 实测：默认勾选与模式说明切换；混乱 Markdown 卡片 → 账单含「格式整理」、右侧 2 个本章问答按钮、顶栏待复习 2、卡片正面为问题、翻面显示「回答 + 答案」；普通文本 → 账单含格式整理与自动分节、目录 3 条、待复习 0；取消勾选标准卡片 → 本地解析 0 token、待复习 2；费用面板显示「格式整理」用途；0 JS 异常。测试草稿、`sources.prev.json` 和临时 Chrome/脚本已清理；README 第九/十四/十七节已更新。

---

## 阶段 41 · 「复习卡」专用收藏夹 + 按当前页面自动选择粘贴落点

- **新增长期收藏夹**：`data/sources.json` 增加来源「复习卡」（`id: review_cards`，`data/review_cards/<时间戳>/` + `audio/review_cards/<时间戳>.mp3`），与「我的粘贴」（`drafts`）并列。第一次打开即可在顶部来源里选到；没有内容时显示空页面提示，书/章下拉禁用，底部删除按钮隐藏。
- **按当前页面自动路由**：底板「📋 粘贴生成」会看当前来源——停在「我的粘贴」时仍存 `drafts`；停在「复习卡」页面或打开其中任意一张复习卡后再点粘贴，自动存 `review_cards`，普通文本和问答卡都遵循同一规则。粘贴弹窗新增「📁 存入：…」提示（复习卡带高亮），账单首行写「存放位置：复习卡（data/review_cards/ + audio/review_cards/）」或「我的粘贴（data/drafts/ + audio/drafts/）」，生成 toast 也提示「已存入复习卡 / 已存入我的粘贴」。
- **后端与脚本**：`tools/paste_tts.py` 新增 `--collection drafts|review_cards`，落盘路径、`book`、`index.json` 的 `data`/`qa` 全部按收藏夹生成；`POST /api/paste` 新增 `collection` 字段，校验 `review_cards/` 或 `drafts/` 前缀、按收藏夹检查时间戳冲突，`_register_draft` 泛化为 `_register_paste()` 并登记到对应来源；`POST /api/paste-delete` 支持删 `review_cards/` 下的条目，删空复习卡后保留来源与空页面（我的粘贴沿用旧行为：删空移除来源）。整理后的 `normalized.txt` 也写到对应收藏夹。
- **前端**：底部按钮在复习卡里显示「🗑 删除这张复习卡」（草稿仍是「删除这条草稿」）；粘贴弹窗底部列表按当前收藏夹列出条目（标题/提示同步切换），打开或删除都作用在正确收藏夹；删除当前复习卡后自动切到同来源下一张，删空则留在空页面等待下次粘贴。
- **数据与公开仓库**：本机创建 `data/review_cards/`、`audio/review_cards/`，`sync_public.sh` 自检增加这两个私人目录的排除。已用真实 API + 无头 Chrome 验证：复习卡来源/记账/刷新、弹窗提示与列表切换、「我的粘贴」仍指向 drafts、底部按钮两段确认删除、删空后的空页面；0 JS 异常；测试条目和临时文件已清理，未触碰既有草稿。

---

## 阶段 42 · 长文不拆也能一次生成：单章内自动分块整理 + 分块合成

- **为什么改**：拿完整《模型卡指南》这类两万多字、甚至 4–8 万字的材料去粘贴时，单次整理模型输出会被截断，Qwen 3.1 TTS Flash 单次请求也有约 2 万字符的服务端上限（实测 22,821 字直接 HTTP 400：`Each request sends text is limited: 20000`），以前只能让用户手动把文章一分为二、做成上下两章。
- **整理分块**：`serve.py` 的 `_split_normalize_chunks` 在原文超过 2.4 万字时按 Markdown 标题 / 段落 / 句子切块，逐块调用整理模型（Qwen 3.7 Flash 等，单次输出上限 2.4 万 token、超时 300 秒），再合并、去重；每块照常按 `purpose:"normalize"` 记用量账本，46k 字的完整指南也能一次整理完。
- **TTS 分块**：`tools/paste_tts.py` 新增 `split_tts_chunks`，清洗后的文本超过 9,000 字就按卡片或段落切成小块（Edge 与 Qwen 都走这条路），最多 3 块并发合成；Qwen 用字节码率算每块真实时长、把后面块的时间偏移接上，所有音频拼成**同一个 MP3**、所有词/句时间轴拼成**同一条时间轴**，落盘仍是一个 chapter，内部的问答小节照常可点着跳。
- **上限与等待**：前端和 `serve.py` 的 `PASTE_MAX_CHARS`、`tools/paste_tts.py` 的 `PASTE_MAX_CLEAN_CHARS` 一起放到 200,000 字（约 12 万 token）；`PASTE_TIMEOUT=3600` 最多等 60 分钟，生成中显示已用秒数，并提醒超长文 Qwen 会产出较大的 MP3、建议长文先用 Edge。
- **验证**：README 第十七节同步更新；公开仓库提交 `2d44fe7`，之后用 46k 字指南和 20k 字级长文验证过一次粘贴、一个 chapter、多小节目录。

---

## 阶段 43 · 生成详情：每一章都交代是谁生成、大概花了多少钱

- **为什么改**：听的时候想知道这章 MP3 和逐句时间轴是哪个模型做的、花了多少钱、为什么没有用免费的 Edge TTS；最早把信息常驻放在正文下方，用户觉得占地方，改成底栏右下角和「循环 3 遍」同一行的小按钮「生成详情」，点开右下角小窗，按 `Esc`、点 `✕` 或点小窗外关闭。
- **小窗里写什么**：配音 + 时间轴的引擎（如 `Qwen 3.1 TTS Flash（qwen-audio-3.1-tts-flash）` 或 `Edge TTS（edge-tts）`）、是否经过 AI 格式整理、潜在花费怎么拆（配音、格式整理分别多少 tokens / 估算多少元、合计多少），并注明「本地按标价估算，不是阿里云实际扣款；免费额度内实际账单可能为 ¥0，以阿里云账单为准」。还会说明为什么没用 Edge TTS：Edge 是默认优先的免费引擎，这次 Edge 失败才自动转到 Qwen；新生成的章节会把具体失败原因写进 `meta.generation.fallback_reason` 并在小窗显示。
- **记录与回填**：新生成的粘贴章节由 `serve.py` 同时把 `meta.generation` 写进 `ch01.sentences.json` 和 `index.json`；已有章节新增 `tools/backfill_generation_info.py` 从 `data/usage/YYYY-MM-DD.jsonl` 回填，可重复运行、支持 `--dry-run` 预演；更早的 whisper / 外部导入章节没有记录就显示「生成模型未记录 · 费用未记录」，不编造。
- **验证**：先做正文下方常驻条（`3a1fd1d`），无头 Chrome 截图核对模型名和费用；再按用户要求收进弹窗（`03d1a32`），测过 Qwen 章节、Edge 章节、旧记录章节和按 `Esc` 关闭；公开仓库提交并推送。

---

## 阶段 44 · 「模型测评」收藏夹：Argument Lens 的「朗读」一键送进 EchoRead

- **为什么改**：在 Argument Lens 看 English / 中文对照时想直接听，不想复制粘贴、再选文件夹、再点生成；于是 Argument Lens 面板右上角加「🔊 朗读」，EchoRead 这边新增第三个长期收藏夹「模型测评」（`id: lm_eval`），落盘在 `data/lm_eval/<时间戳>/` + `audio/lm_eval/<时间戳>.mp3`。
- **桥接方式**：点 Argument Lens 的「朗读」后新开 EchoRead 标签页，文本放在只留在本机浏览器、不发给服务器的 URL 哈希里；EchoRead 读出后自动切到「模型测评」收藏夹、填好文本 / 标题 / Qwen 3.1 TTS Flash（龙颜女声）/ 1.0x 速度并自动提交生成。也可以停在「模型测评」来源手动点「粘贴生成」。
- **收藏夹长期保留**：`PASTE_COLLECTIONS` 扩成 `drafts` / `review_cards` / `lm_eval` 三项，`PASTE_KEEP_WHEN_EMPTY` 加入 `lm_eval`（删空后来源和空状态页保留，不消失）；粘贴删除、账单、列表文案和 `tools/paste_tts.py` 的 `--collection` 都同步支持三项；底栏删除按钮在模型测评页面显示「🗑 删除这条模型测评朗读」。
- **验证**：Argument Lens 无头 Chrome 实测 ch04 N001 点「朗读」→ EchoRead 自动生成 20 句 / 1 分 25 秒 MP3、Qwen 3.1 TTS Flash 龙颜女声、估算 ¥0.013 并自动播放，文字与面板一致；测试假数据已删；公开仓库提交 `82eba7f`。

---

## 阶段 45 · 「管家硬件」收藏夹：给硬件材料单独开一个可听文件夹

- **为什么改**：健康管家硬件相关的文本和课程会越来越多，不想和「我的粘贴」「复习卡」「模型测评」混在一起，希望在顶部来源里有一个固定文件夹，直接把文字转成 MP3 和逐句文稿来听。
- **落地**：`data/sources.json` 增加「管家硬件」（`id: butler_hardware`，排在 Karpathy 之后、「我的粘贴」之前）；建 `data/butler_hardware/` 与 `audio/butler_hardware/`；`PASTE_COLLECTIONS`、`PASTE_KEEP_WHEN_EMPTY`、`tools/paste_tts.py --collection`、前端粘贴路由、空状态提示、粘贴存入提示与删除按钮（「🗑 删除这条资料」）全部支持；停在管家硬件来源点「粘贴生成」就存入这两个目录，删空后来源仍保留。
- **验证**：用临时条目验证「停在管家硬件 → 粘贴生成 → 存进 `butler_hardware` → 删除 → 目录为空、来源还在」；其他收藏夹不受影响；公开仓库提交 `78f04ec`。

---

## 阶段 46 · 合成完之后还能改标题，保存后全站同步

- **为什么改**：粘贴生成后才发现自动取的标题不合适（比如原来叫「合情推理第1章：从经验到猜想的七步法」，想改成更顺口的「第一章 合情推理」），以前只能重新生成；用户希望后期能直接改标题并保存。
- **怎么用**：粘贴生成的四个收藏夹（`drafts` / `review_cards` / `lm_eval` / `butler_hardware`）打开后，底栏右下角「生成详情」左边新增「改标题」按钮；点开小窗预填当前标题，输入后按回车或点「保存标题」，按 `Esc`、点 `✕` 或点小窗外取消。普通书籍（Harry Potter 等）不显示这个按钮。
- **保存了什么**：`POST /api/rename-title` 只处理粘贴收藏夹，标题去首尾空格、合并多余空白，不能为空、最多 120 字；保存时同步更新 `data/sources.json` 的书名、`index.json` 的书名与章节名、`ch01.sentences.json` 的 `meta.title`、`qa.json` 的章节标题，前端随即更新顶部书名下拉、章节下拉、`#chapterTitle` 和右侧问答面板。**只改显示用的标题**：文件夹名、MP3 文件名、语音和正文都不动（原正文第一句若是「标题：…」，那一句仍照原样朗读）。
- **验证**：接口测过空标题 400、121 字 400、正常改名四类文件全部同步；无头 Chrome 用临时草稿走通「打开小窗 → 改标题 → 保存 → 顶部书名和章节标题同步 → toast 提示」，按 `Esc` 可关闭；非粘贴书不显示按钮；临时条目已删除，用户原有《合情推理》那篇标题没有被改动；公开仓库提交 `6314e80`。

