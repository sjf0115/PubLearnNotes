#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_final.py — 从 extracted.md 生成最终忠实 markdown 博文。
去装饰噪声图/首尾 UI、修参考链接、归一空格、补 frontmatter+H1。
"""
import re
import sys

src, dst = sys.argv[1], sys.argv[2]
lines = open(src, encoding='utf-8').read().split('\n')

FM = [
    '---',
    'title: "Superpowers：给 Claude Code 装上“工程大脑”"',
    'url: "https://mp.weixin.qq.com/s/6Zr-ysk7F2UyaJzJ2YKjeQ"',
    'author: "奔跑的脆皮肠"',
    'date: "2026-06-15 18:00"',
    'source: "微信公众号"',
    '---',
    '',
    '# Superpowers：给 Claude Code 装上“工程大脑”',
    '',
]

out = []
cut = False
for l in lines:
    if l.startswith('id="js_content"'):
        continue
    if l.strip() in ('。', '点击蓝字，关注我们'):
        continue
    # drop decorative brand/QR/banner images (non-content)
    m = re.match(r'^!\[\]\((.*?)\)\s*$', l)
    if m and ('5p8giadRibb' in m.group(1) or 'op_res' in m.group(1)):
        continue
    # reference links: "- LABELhttps://url" -> "- [LABEL](url)"
    rl = re.match(r'^-\s*(.*?)(https?://\S+)\s*$', l)
    if rl and rl.group(1) and 'http' not in rl.group(1):
        out.append('- [%s](%s)' % (rl.group(1).strip(), rl.group(2)))
        continue
    out.append(l)
    # truncate everything after the closing remark
    if '靠谱比惊艳更重要。**' in l:
        cut = True
        break

text = '\n'.join(FM + out).replace('\xa0', ' ')
# collapse >2 blank lines
text = re.sub(r'\n{3,}', '\n\n', text).rstrip() + '\n'
open(dst, 'w', encoding='utf-8').write(text)

print('final lines', text.count('\n'))
print('images', len(re.findall(r'^!\[', text, re.M)))
print('double-bold', text.count('****'), 'nbsp', text.count('\xa0'), 'BOM', text.count('\ufeff'))
