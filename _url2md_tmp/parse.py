#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Rebuild in-order text+image+table+code stream from WeChat page.html div#js_content."""
import sys, re
from html.parser import HTMLParser

BLOCK = ('div','section','p','li','h1','h2','h3','h4','h5','h6','tr','td','th','ul','ol','blockquote')

class JS(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_root = False
        self.depth = 0
        self.buf = []
        self.out = []
        self.skip_depth = 0
        self.img_urls = []
        self.in_pre = False
        self.pre_buf = []

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        if tag == 'div' and d.get('id') == 'js_content':
            self.in_root = True
            self.depth = 1
            return
        if not self.in_root:
            return
        if tag in ('script', 'style'):
            self.skip_depth += 1
            return
        if tag == 'pre':
            self.flush()
            self.in_pre = True
            self.pre_buf = []
            return
        if self.in_pre:
            if tag == 'br':
                self.pre_buf.append('\n')
            return
        if tag == 'img':
            src = d.get('data-src') or d.get('src') or ''
            self.flush()
            self.out.append('[IMG] ' + src)
            self.img_urls.append(src)
            return
        if tag in BLOCK:
            self.depth += 1
        if tag == 'br':
            self.flush()

    def handle_endtag(self, tag):
        if not self.in_root:
            return
        if tag in ('script','style'):
            if self.skip_depth > 0:
                self.skip_depth -= 1
            return
        if tag == 'pre':
            code = ''.join(self.pre_buf)
            code = code.replace('\ufeff','').replace('\xa0',' ')
            self.out.append('[CODE]\n' + code + '\n[/CODE]')
            self.in_pre = False
            return
        if tag in BLOCK:
            self.flush()
            self.depth -= 1
            if self.depth <= 0:
                self.in_root = False

    def handle_data(self, data):
        if not self.in_root or self.skip_depth > 0:
            return
        if self.in_pre:
            self.pre_buf.append(data)
        else:
            self.buf.append(data)

    def flush(self):
        txt = ''.join(self.buf)
        self.buf = []
        txt = txt.replace('\xa0', ' ')
        txt = re.sub(r'[ \t]+', ' ', txt)
        txt = txt.strip()
        if txt:
            self.out.append(txt)

def main():
    path = sys.argv[1]
    with open(path, 'r', encoding='utf-8') as f:
        html = f.read()
    p = JS()
    p.feed(html)
    p.flush()
    print("=== TOTAL BLOCKS: %d ===" % len(p.out))
    print("=== TOTAL IMGS: %d ===" % len(p.img_urls))
    print("=" * 40)
    for b in p.out:
        print(b)

if __name__ == '__main__':
    main()
