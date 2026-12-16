# kaogong-shizheng

考公学习本的时政数据订阅源：每天定时从中国政府网公开列表抓取最新政策条目，生成 App 可订阅的 [`politics.json`](./politics.json)。

## 数据格式

```json
{
  "politics": [
    {
      "date": "2026-12-15",
      "title": "生产安全事故隐患排查治理条例",
      "summary": "",
      "points": [],
      "source": "中国政府网",
      "url": "https://www.gov.cn/..."
    }
  ]
}
```

- 按 `日期 + 标题` 去重，多次运行只新增不重复；
- 仅收录官方列表页已有的标题、日期与原文链接，不自动改写结论、不生成数字，权威表述以原文为准；
- 抓取为 0 条时保留旧文件，避免网络故障或页面改版清空数据。

## 本地运行

需要 Python 3.8+，无第三方依赖：

```bash
python fetch_shizheng.py             # 抓取并与旧 politics.json 合并，默认保留 300 条
python fetch_shizheng.py --no-merge  # 仅保留本次结果
python fetch_shizheng.py --limit 40  # 每个来源最多解析条数
```

## 定时更新

已内置 GitHub Actions：`.github/workflows/update-shizheng.yml`，默认每天北京时间约 08:23 运行，也可在 Actions 页面手动 `Run workflow`。更新后自动提交 `politics.json`。

## 在 App 中订阅

将本仓库的原始文件地址（Raw）填入考公学习本「时政」页的订阅地址：

```text
https://raw.githubusercontent.com/<用户名>/<仓库名>/main/politics.json
```

> 仓库需为公开（Public），App 才能匿名读取 Raw 文件。国内移动网络访问 `raw.githubusercontent.com` 可能不稳定，必要时改用 jsDelivr 镜像或国内对象存储。
