#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""extract.py v2 — 从 page.html 正文容器按文档顺序忠实重建 Markdown。

针对微信公众号结构定制：
- code-snippet: <pre><code>每行一个</code></pre>，逐 <code> 还原换行；空行用 BOM(\ufeff)。
- 双重加粗 <b><strong> -> **，收敛连续 * 与空标记。
- 图片真实 URL 在 data-src，去掉 #imgIndex 锚点；跳过 op_res/头像等 UI 噪声图。
- 代码块若含 ``` 用 4 反引号围栏，避免内嵌标记破坏。
用法: python3 extract.py page.html > extracted.md
"""
import sys
import re
from html.parser import HTMLParser

CONTAINER_IDS = {'js_content'}
BLOCK_TAGS = {'p', 'li', 'blockquote'}
HEAD_TAGS = {'h1', 'h2', 'h3', 'h4', 'h5', 'h6'}
INLINE_WRAP = {'strong': '**', 'b': '**', 'em': '*', 'i': '*'}
NOISE_IMG = ('op_res', 'wx.qlogo.cn', 'qthrcode')


class MD(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_content = False
        self.skip = 0
        self.out = []
        self.buf = []
        self.cur_block = None
        self.stack = []
        self.in_pre = 0
        self.pre_buf = []
        self.pre_first_code = True
        self.pending_href = None

    def flush(self):
        if self.cur_block is None:
            return
        text = ''.join(self.buf)
        text = text.replace('\ufeff', '')
        text = re.sub(r'[ \t]+', ' ', text).strip()
        text = re.sub(r'^[•·\u2022\u00b7]\s*', '', text)
        text = self.collapse_markers(text)
        if text:
            if self.cur_block in HEAD_TAGS:
                self.out.append('#' * int(self.cur_block[1]) + ' ' + text)
            elif self.cur_block == 'li':
                self.out.append('- ' + text)
            elif self.cur_block == 'blockquote':
                self.out.append('> ' + text)
            else:
                self.out.append(text)
        self.buf = []
        self.cur_block = None

    @staticmethod
    def collapse_markers(t):
        t = re.sub(r'\*{4,}', '**', t)
        t = t.replace('****', '')
        return t

    def start_block(self, tag):
        self.flush()
        self.cur_block = tag
        self.buf = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if not self.in_content and tag == 'div' and a.get('id') in CONTAINER_IDS:
            self.in_content = True
        if not self.in_content:
            return
        if tag in ('script', 'style'):
            self.skip += 1
            return
        if self.in_pre:
            if tag == 'br':
                self.pre_buf.append('\n')
            elif tag == 'code':
                if not self.pre_first_code:
                    self.pre_buf.append('\n')
                self.pre_first_code = False
            return
        if tag == 'section':
            self.flush()
            return
        if tag == 'pre':
            self.flush()
            self.in_pre += 1
            self.pre_buf = []
            self.pre_first_code = True
            return
        if tag == 'img':
            url = a.get('data-src') or a.get('src') or ''
            url = url.split('#')[0]
            if url and not url.startswith('data:') and not any(n in url for n in NOISE_IMG):
                self.flush()
                self.out.append('![](' + url + ')')
            return
        if tag in HEAD_TAGS:
            self.start_block(tag)
        elif tag in BLOCK_TAGS:
            if self.cur_block is None or self.cur_block in HEAD_TAGS:
                self.start_block(tag)
        elif tag == 'blockquote':
            self.start_block('blockquote')
        elif tag in INLINE_WRAP:
            self.buf.append(INLINE_WRAP[tag])
            self.stack.append(INLINE_WRAP[tag])
        elif tag == 'code':
            self.buf.append('`')
            self.stack.append('`')
        elif tag == 'a':
            self.pending_href = a.get('href', '')
            self.buf.append('[')
            self.stack.append(('a', self.pending_href))

    def handle_endtag(self, tag):
        if not self.in_content:
            return
        if tag in ('script', 'style') and self.skip:
            self.skip -= 1
            return
        if tag == 'section':
            self.flush()
            return
        if self.in_pre:
            if tag == 'pre':
                self.in_pre -= 1
                code = ''.join(self.pre_buf).replace('\ufeff', '').strip('\n')
                fence = '````' if '```' in code else '```'
                self.out.append(fence + '\n' + code + '\n' + fence)
            return
        if tag == 'code' and self.stack and self.stack[-1] == '`':
            self.buf.append('`'); self.stack.pop()
        elif tag in INLINE_WRAP and self.stack and self.stack[-1] == INLINE_WRAP[tag]:
            self.buf.append(INLINE_WRAP[tag]); self.stack.pop()
        elif tag == 'a' and self.stack and isinstance(self.stack[-1], tuple):
            _, href = self.stack.pop()
            self.buf.append('](' + href + ')')
        elif tag in HEAD_TAGS or tag in BLOCK_TAGS:
            if self.cur_block in HEAD_TAGS and tag in HEAD_TAGS:
                self.flush()
            elif tag == 'li' or (tag == 'p' and self.cur_block == 'p') or tag == 'blockquote':
                self.flush()

    def handle_data(self, data):
        if not self.in_content or self.skip:
            return
        if self.in_pre:
            self.pre_buf.append(data)
            return
        if self.cur_block is None:
            if not data.strip():
                return
            self.start_block('p')
        self.buf.append(data)


def main():
    html = open(sys.argv[1], encoding='utf-8', errors='ignore').read()
    j = html.find('id="js_content"')
    p = MD()
    if j > 0:
        html = html[j:]
        p.in_content = True
    p.feed(html)
    p.flush()
    print('\n\n'.join(p.out))


if __name__ == '__main__':
    main()
