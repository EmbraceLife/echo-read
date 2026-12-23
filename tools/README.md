# tools/ —— 数据脚本

两支：`build_data.py` 把「转写碎片」变成「一句一行 + 时间轴」并维护 `index.json`；`mp4_to_mp3.sh` 把视频抽出成网站用的 mp3（原 mp4 保留）。

## mp4_to_mp3.sh —— 视频转 mp3

```bash
bash tools/mp4_to_mp3.sh 视频.mp4                 # 同目录出同名 .mp3
bash tools/mp4_to_mp3.sh 视频.mp4 ch01.mp3       # 指定输出（网站章节音频按 chNN.mp3 命名）
bash tools/mp4_to_mp3.sh a.mp4 b.mp4 ...          # 批量
```

依赖 ffmpeg（`brew install ffmpeg`）。只抽音频流（`-vn`），libmp3lame VBR q5，44.1k 立体声；视频文件本身不删不改。

## build_data.py —— 转写碎片 → 句子文件

## 它解决什么问题

转写工具按停顿切块，一句话常被切成三四块，时间戳标在块上：

```
Mr.           00:11.340-00:11.820
and Mrs.      00:11.820-00:12.220
Dursley of …  00:12.220-00:17.980
```

阅读器要的是整句。脚本把碎片粘回去，取第一块的 `start`、最后一块的 `end` 作为这句的时间轴。粘的判据：

- 见到句末标点（`. ! ?` 以及收尾的引号）就断句
- 但 `Mr.` `Mrs.` `Dr.` `No.` 这类缩写、单字母人名缩写（`J.`）、小数点后面的点，不算句末
- 两块之间静默超过 `--gap` 秒（默认 1.5）时强行断开，兜住「转写漏了句号」的情况

## 用法

一章：

```bash
python3 tools/build_data.py \
  --raw data/hp/book1/raw/chapter1.json \
  --book hp/book1 --ch 1 --index data/hp/book1/index.json \
  --audio audio/hp/book1/ch01.mp3 --title "Chapter 1"
```

一整本（自动按 `chapterN.json` 排序、逐章生成并登记）：

```bash
python3 tools/build_data.py --raw-dir data/hp/book1/raw --book hp/book1 \
  --index data/hp/book1/index.json --audio-dir audio/hp/book1
```

## 参数

| 参数 | 默认 | 作用 |
|---|---|---|
| `--raw` / `--raw-dir` | — | 一章的转写 / 一整本的转写目录（二选一） |
| `--book` | 必填 | 「来源/书」两段，如 `hp/book1` |
| `--ch` | — | 单文件模式下的章号 |
| `--title` | 空 | 章节标题，显示在顶栏 |
| `--audio` / `--audio-dir` | 空 | 这一章的 mp3 相对路径 / 整本的音频目录（按 `chNN.mp3`） |
| `--index` | — | 这套内容的 `index.json` 路径（`--no-index` 时可省） |
| `--no-index` | 关 | 只写句子文件，不动索引 |
| `--lead-ms` | 500 | 文字领先声音多少毫秒 |
| `--gap` | 1.5 | 静默超过几秒强行断句 |

## 它会写什么

- `data/<来源>/<书>/chNN.sentences.json`
- `data/<来源>/<书>/index.json`（不存在就新建；存在就替换这一章的登记，其余章原样保留）

在**仓库根目录**跑（脚本按仓库根的相对路径写文件）。转写多、想并联跑也随意，每章之间不共享状态。
