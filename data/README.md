# data/ —— 你的数据都在这里

三级结构：**来源（source）→ 书 / 课（book）→ 章**。除了样例，其余都由你自己准备或由 App / 脚本生成。**没有一份是需要手动拼的**：要么脚本生成，要么 App 自己写。

## 文件清单

| 文件 / 目录 | 谁产生 | 要提交到 git 吗 | 说明 |
|---|---|---|---|
| `sources.json` | 你维护 | 可以 | 注册表：列出来源、每一套书/课，以及它们的 `index.json` 在哪；顶栏三级下拉照它建 |
| `<source>/<book>/index.json` | `tools/build_data.py` 生成 | 可以 | 这套内容的章节登记表：有几章、每章的音频和句子文件在哪 |
| `<source>/<book>/ch01.sentences.json` … | `tools/build_data.py` 生成 | 不建议 | 一章一个句子文件；原文多半有版权，`.gitignore` 默认挡掉 |
| `<source>/<book>/raw/chapter1.json` … | 你的转写工具（Whisper 等） | 不建议 | 原始转写，体积大、且只是中间产物，默认被挡掉 |
| `<source>/<book>/corrections.json` | **你 + AI** 维护 | 建议 | 这套内容听错词的校正表，空表模板已经在这里 |
| `<source>/<book>/notes.json` | App 自动写（读完第一条注释就有了） | 不建议 | 你写的注释，属于私人内容 |
| `<source>/<book>/srs.json` | App 自动写（卡片进度） | 不建议 | 卡片复习进度，属于私人内容 |
| `sample/alice-01.sentences.json` | 仓库自带 | 是 | 公版样带的句子文件，只为让你 clone 下来就能跑 |

`.gitignore` 已经挡掉了 `hp/`、`jeremy/`、`karpathy/` 这些私人目录，以及 `notes.json`、`srs.json`、`raw/**/*.json`，所以正常 `git add` 不会把你的私人内容推上去。

## index.json 长什么样

```json
{
  "book": "hp/book1",
  "title": "My audiobook",
  "leadMs": 500,
  "corrections": "data/hp/book1/corrections.json",
  "chapters": [
    {
      "chapter": 1,
      "title": "Chapter 1",
      "audio": "audio/hp/book1/ch01.mp3",
      "data": "data/hp/book1/ch01.sentences.json",
      "duration": 1908.04,
      "count": 395
    }
  ]
}
```

- `leadMs`：文字领先声音多少毫秒，500 就是句子高亮比声音早半秒亮起来（默认 500，够用）
- `duration`：这一章音频多长（秒）。脚本会用 `ffmpeg` 探，探不到就取最后一句的 `end + 1`
- `count`：这一章几句，脚本算的，用来在顶部显示

这个文件由 `tools/build_data.py` 维护：跑一章就更新一章，跑整本就整本登记。手写也行，但没必要。

## 句子文件长什么样

```json
{
  "meta": {
    "book": "hp/book1",
    "chapter": 1,
    "title": "Chapter 1",
    "audio": "audio/hp/book1/ch01.mp3",
    "duration": 1908.04,
    "leadMs": 500,
    "source": "raw transcript → sentences rebuilt by tools/build_data.py"
  },
  "segments": [
    { "id": 0, "start": 1.2, "end": 5.12, "text": "Chapter 1", "src": [0] },
    { "id": 1, "start": 11.34, "end": 17.98,
      "text": "The cat sat on the mat, and the dog looked at the cat.",
      "src": [1, 2, 3] }
  ]
}
```

- `start` / `end`：这一句在音频里的起止秒数。App 就靠它跳句、靠它对进度条
- `text`：整句原文。词是怎么分的不用写进文件，App 打开时自己分
- `src`：这一句由原始转写的第几块拼起来的，出问题时方便回头查

## `<source>/<book>/corrections.json` —— 和 AI 一起做的那一步

转写会把专名听错。这类错**不要在 raw 里改**：raw 是你的原始证据，改了就查不出错在哪。正确的位置是这套内容目录下的校正表。

字段：

| 字段 | 说明 |
|---|---|
| `ch` | 第几章生效。写 `1` = 只改第 1 章；写 `"*"` = 全书都改 |
| `from` | 转写里那个错的写法，逐字照抄（大小写不敏感） |
| `to` | 应该是什么 |
| `why` | 为什么改。写给人看，也方便 AI 下一轮不要改回去 |

示例：

```json
{
  "v": 1,
  "items": [
    { "ch": 1, "from": "undersley-ish", "to": "unDursleyish", "why": "专名听错：原文是整词，无连字符" },
    { "ch": 1, "from": "muckle", "to": "Muggle", "why": "专名听错" },
    { "ch": "*", "from": "Hermione", "to": "Hermione", "why": "示例：全书统一写法" }
  ]
}
```

**给 AI 的提示词**（把这段连同原文一起丢给豆包或别的 AI）：

> 下面是一章有声书的转写和真正的原文。转写里有听错的词（人名、地名、生造词最容易错）。
> 请只挑「确实是转写听错」的地方，按这个模板更新 JSON，不要改标点风格、不要改正常措辞：
>
> ```json
> { "ch": 1, "from": "错的写法（逐字照抄转写）", "to": "正确写法", "why": "一句话说明" }
> ```
>
> 输出时把新条目追加进 `items`，保持 `v: 1` 不变。拿不准的不要写进来。

写完之后刷新页面就生效：App 打开每一章时先套这张表，再分词。旧注释不会丢——之前写在错词上的注释，启动时会自动搬到改对之后的词上。

## notes.json —— App 自动生成，格式供参考

你写第一条注释时它就出现了，不用预先建。想批量生成（比如让 AI 一次性写好一批），格式如下：

```json
{
  "v": 1,
  "updatedAt": "2026-12-16T10:45:06.752Z",
  "entries": {
    "w:beefy": {
      "type": "word",
      "key": "beefy",
      "display": "beefy",
      "note": "# beefy\n\n## 意思\n\n肌肉发达的、壮实的。\n\n> He was a big, beefy man.",
      "kind": "生词",
      "tags": ["幽默"],
      "at": { "ch": 1, "si": 1 },
      "createdAt": 1765885506752,
      "updatedAt": 1765885506752
    }
  }
}
```

- `entries` 的 key 规则：单词是 `w:` + 小写词形，短语是 `p:` + 用空格连起来的小写词形（`p:good for nothing`）
- `type`：`word` / `phrase`
- `note`：Markdown 原文，App 渲染它
- `kind`：主类，`生词` / `表达` / `语法` / `待补`
- `tags`：附加标签，`幽默` / `启发`
- `at`：这条注释是在哪一句上写的（`ch` 章号，`si` 句号）。复习台「搜索框空、没有标签」时播的就是这些句子；没有 `at` 的老条目会退回到这个短语在全书第一次出现的位置

写进这套内容 `notes.json` 的东西，下次打开 App 会合并进浏览器里那份（两边都有时，新的覆盖旧的）；换一套内容，注释互不串台。
