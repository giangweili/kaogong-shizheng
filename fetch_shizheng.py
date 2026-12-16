#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
考公学习本 · 时政抓取器（方案②：定时抓取 + 固定 JSON）

从官方公开列表页抓取最新政策 / 时政条目的标题、日期与原文链接，
生成 App「时政订阅」可直接使用的 politics.json：

    {
      "politics": [
        {"date": "YYYY-MM-DD", "title": "...", "summary": "",
         "points": [], "source": "中国政府网", "url": "https://..."}
      ]
    }

设计原则：
- 只搬运官方列表页已有的标题、日期和链接，不自动改写会议结论、
  不臆造数字；摘要与要点留空，权威表述以原文链接为准。
- 仅使用 Python 标准库，可在 Windows / macOS / Linux、
  GitHub Actions、腾讯云 / 阿里云函数中直接运行。
- 与已有 politics.json 按“日期 + 标题”合并去重，原子写入；
  当本次抓取为 0 条且存在旧文件时，不覆盖旧文件并返回非零码，
  避免网络故障或页面改版把订阅源清空。

用法：
    python fetch_shizheng.py                 # 抓取默认源并合并同目录 politics.json
    python fetch_shizheng.py --no-merge      # 不合并旧文件，仅保留本次结果
    python fetch_shizheng.py --limit 40      # 每个源最多解析条数
    python fetch_shizheng.py --source https://example.gov.cn/news/
"""

import argparse
import gzip
import json
import os
import re
import sys
import zlib
from datetime import datetime
from html import unescape
from urllib.parse import (urlencode, urljoin, urlparse, parse_qsl,
                          urlunparse)
from urllib.request import Request, urlopen

try:  # Windows 控制台默认 GBK 时，尽量用 UTF-8 输出，避免打印中文报错
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

# (来源显示名, 列表页 URL)。需要增加权威栏目时，按同样结构追加即可。
DEFAULT_SOURCES = [
    ("中国政府网", "https://www.gov.cn/pushinfo/v150203/index.htm"),  # 最新政策聚合
    ("中国政府网", "https://www.gov.cn/zhengce/"),                    # 政策频道
]

DATE_RE = re.compile(r"(20\d{2})\s*[-/年.]\s*(\d{1,2})\s*[-/月.]\s*(\d{1,2})")
LINK_RE = re.compile(r"<a[^>]+href=[\"']([^\"']+?)[\"'][^>]*>(.*?)</a>", re.I | re.S)
TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
ARTICLE_HINT_RE = re.compile(r"content_\d+|/20\d{4}/|/n1/20\d{2}/")


def log(*args):
    print("[%s]" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"), *args)


def http_get(url, timeout=20):
    """发起 GET，自动处理 gzip/deflate 与常见中文编码，返回 HTML 文本。"""
    req = Request(url, headers={
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/124.0.0.0 Safari/537.36"),
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    })
    with urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        encoding_header = resp.headers.get("Content-Encoding", "").lower()
        content_type = resp.headers.get("Content-Type", "")

    if "gzip" in encoding_header:
        raw = gzip.decompress(raw)
    elif "deflate" in encoding_header:
        try:
            raw = zlib.decompress(raw)
        except zlib.error:
            raw = zlib.decompress(raw, -zlib.MAX_WBITS)

    encoding = None
    m = re.search(r"charset=([\w-]+)", content_type, re.I)
    if m:
        encoding = m.group(1)
    if not encoding:
        head = raw[:4096].decode("ascii", errors="ignore")
        m = re.search(r'charset=["\']?([\w-]+)', head, re.I)
        if m:
            encoding = m.group(1)

    for enc in (encoding, "utf-8", "gb18030"):
        if not enc:
            continue
        try:
            return raw.decode(enc, errors="strict")
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="ignore")


def norm_date(text):
    """把 2026-12-15 / 2026/12/15 / 2026年12月15日 统一为 YYYY-MM-DD。"""
    m = DATE_RE.search(text or "")
    if not m:
        return None
    year, month, day = (int(x) for x in m.groups())
    try:
        return datetime(year, month, day).strftime("%Y-%m-%d")
    except ValueError:
        return None


def clean_text(fragment):
    text = TAG_RE.sub("", fragment)
    text = unescape(text)
    return WS_RE.sub(" ", text).strip()


BLOCK_RE = re.compile(r"<li\b[^>]*>(.*?)</li>", re.I | re.S)
TRACK_KEYS = {"from", "spm", "utm_source", "utm_medium", "utm_campaign",
              "utm_term", "utm_content"}


def canonical_url(url):
    """规范化文章链接用于去重：统一 https/小写域名、去 fragment 与跟踪参数。"""
    try:
        parsed = urlparse(url)
        query = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
                 if k.lower() not in TRACK_KEYS and not k.lower().startswith("utm_")]
        return urlunparse((
            "https", parsed.netloc.lower(), parsed.path or "/",
            "", urlencode(query), ""))
    except Exception:
        return url


def dedup_by_url(items):
    """同一文章链接只保留标题最完整（最长）的一条。"""
    index = {}
    result = []
    for item in items:
        cu = canonical_url(item.get("url", ""))
        if cu and cu in index:
            pos = index[cu]
            if len(item.get("title", "")) > len(result[pos].get("title", "")):
                result[pos] = item
            continue
        index[cu] = len(result)
        result.append(item)
    return result


def parse_list(html, base_url, source_name, limit):
    """按列表项分块提取，保证日期与标题属于同一条目；块内选最完整的链接标题。"""
    items = []
    seen_urls = {}
    is_gov = "gov.cn" in urlparse(base_url).netloc

    blocks = BLOCK_RE.findall(html)
    if len(blocks) < 3:  # 个别栏目不用 li 时退化为整页扫描
        blocks = [html]

    for block in blocks:
        date = norm_date(block)
        if not date:
            continue

        best = None
        for match in LINK_RE.finditer(block):
            href, inner = match.group(1), match.group(2)
            title = clean_text(inner)

            if len(title) < 8:
                continue
            if href.startswith(("#", "javascript:", "mailto:", "tel:")):
                continue

            full_url = urljoin(base_url, href)
            parsed = urlparse(full_url)
            if parsed.scheme not in ("http", "https"):
                continue
            # 政府网只保留具体文章页，过滤栏目首页 / 导航 / 附件。
            if is_gov and not ARTICLE_HINT_RE.search(parsed.path):
                continue

            candidate = {
                "date": date,
                "title": title,
                "summary": "",
                "points": [],
                "source": source_name,
                "url": full_url,
            }
            if best is None or len(title) > len(best["title"]):
                best = candidate

        if not best:
            continue

        cu = canonical_url(best["url"])
        if cu in seen_urls:
            pos = seen_urls[cu]
            if len(best["title"]) > len(items[pos]["title"]):
                items[pos] = best
            continue

        seen_urls[cu] = len(items)
        items.append(best)
        if len(items) >= limit:
            break

    return items


def load_existing(path):
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            arr = data.get("politics", [])
        elif isinstance(data, list):
            arr = data
        else:
            arr = []
        return [x for x in arr
                if isinstance(x, dict) and x.get("date") and x.get("title")]
    except Exception as exc:  # 旧文件损坏不应阻断本次抓取，但要提示
        log("警告：旧 JSON 读取失败，将不参与合并：", exc)
        return []


def merge_items(old_items, new_items, keep):
    """按 date||title 去重；同键时用非空的新字段补全（新数据优先）。"""
    merged = {}
    for item in old_items + new_items:
        key = str(item.get("date")) + "||" + str(item.get("title")).strip()
        if key not in merged:
            merged[key] = dict(item)
            continue
        cur = merged[key]
        for k, v in item.items():
            if v not in ("", [], None):
                cur[k] = v

    result = list(merged.values())
    result.sort(key=lambda x: (x.get("date", ""), x.get("title", "")),
                reverse=True)
    return result[:keep]


def atomic_write_json(path, payload):
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp_path, path)


def main():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    parser = argparse.ArgumentParser(description="抓取官方时政/政策列表并生成 App 订阅 JSON")
    parser.add_argument("--out", default=os.path.join(script_dir, "politics.json"),
                        help="输出 JSON 路径（默认脚本同目录 politics.json）")
    parser.add_argument("--limit", type=int, default=30,
                        help="每个来源最多解析条数，默认 30")
    parser.add_argument("--keep", type=int, default=300,
                        help="合并历史后最多保留条数，默认 300")
    parser.add_argument("--timeout", type=int, default=20, help="单次请求超时秒数")
    parser.add_argument("--no-merge", action="store_true",
                        help="不读取/合并旧输出，仅保留本次抓取结果")
    parser.add_argument("--source", action="append", default=[],
                        help="追加的列表页 URL，可重复传入")
    args = parser.parse_args()

    sources = list(DEFAULT_SOURCES)
    for url in args.source:
        host = urlparse(url).netloc or "自定义来源"
        sources.append((host, url))

    fresh = []
    for name, url in sources:
        try:
            log("抓取：%s <%s>" % (name, url))
            html = http_get(url, timeout=args.timeout)
            items = parse_list(html, url, name, args.limit)
            log("  解析到 %d 条" % len(items))
            fresh.extend(items)
        except Exception as exc:
            log("  失败：%s: %s" % (type(exc).__name__, exc))

    # 多源之间先按链接、再按日期+标题去重
    fresh = dedup_by_url(fresh)
    fresh = merge_items([], fresh, keep=args.keep)

    old_items = [] if args.no_merge else load_existing(args.out)
    old_keys = {str(x.get("date")) + "||" + str(x.get("title")).strip()
                for x in old_items}
    added = sum(1 for x in fresh
                if (x["date"] + "||" + x["title"]) not in old_keys)

    if not fresh:
        if old_items:
            log("本次未抓取到任何条目，保留原有 %d 条数据，不覆盖文件。"
                % len(old_items))
        else:
            log("未抓取到任何条目，且没有可保留的旧文件。")
        return 2

    final_items = merge_items(old_items, fresh, args.keep)
    payload = {
        "politics": final_items,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "sources": [url for _, url in sources],
        "note": "标题、日期与原文链接来自官方公开列表；摘要与要点请以原文为准。",
    }
    atomic_write_json(args.out, payload)
    log("完成：本次新增 %d 条，文件共 %d 条 -> %s"
        % (added, len(final_items), args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
