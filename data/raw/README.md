# data/raw/ —— 放原始转写

```
data/raw/
└── book1/
    ├── chapter1.json
    ├── chapter2.json
    └── ...
```

一章一个 JSON，按 `chapterN.json` 命名（不带两位补零，脚本按数字排）。这里放**转写工具的原样输出**，不要手工改：听错的词去 `data/corrections.json` 登记，脚本会处理。

`tools/build_data.py` 两种格式都认：

**A. `{"segments": [...]}`（Whisper 默认 json）**

```json
{ "segments": [ { "start": 11.34, "end": 11.82, "text": "Mr." } ] }
```

**B. 列表 + `timestamp` 字符串**

```json
[ { "text": "Mr.", "timestamp": "00:11.340-00:11.820" } ]
```

Whisper 生成 A 的最短命令：

```bash
whisper ch01.mp3 --model small --language en --output_format json
```

模型选 `small` 通常够用；专名错得多就换 `medium`，代价是慢好几倍。`--word_timestamps` 不需要，句子级时间轴已经够跳句了。

这个目录默认被 `.gitignore` 挡掉（`raw/**/*.json`）：转写体积大、可重建，不适合进仓库。
