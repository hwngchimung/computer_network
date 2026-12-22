"""Build a standalone, scalable benchmark graphic using only Python."""
import json
import sys
from pathlib import Path


def chart(summary, rounds, delay):
    a, b = summary
    ink, gray, paper, line = '#102e46', '#486176', '#ffffff', '#d3dfe5'
    off, on, amber = '#496883', '#00796c', '#a14d08'
    items = ['<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="900" viewBox="0 0 1600 900">',
             '<title>Thời gian phản hồi, tỷ lệ HIT và lưu lượng từ origin</title>',
             '<g font-family="Arial, DejaVu Sans, sans-serif">']

    def label(x, y, text, size=24, color=ink, bold=False, anchor='start'):
        weight = 700 if bold else 400
        items.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" '
                     f'text-anchor="{anchor}" font-weight="{weight}">{text}</text>')

    def rect(x, y, w, h, fill):
        items.append(f'<rect x="{x}" y="{y}" width="{w:.2f}" height="{h}" fill="{fill}"/>')

    def number(n, digits=2):
        return f'{n:.{digits}f}'.replace('.', ',')

    def integer(n):
        return f'{n:,}'.replace(',', ' ')

    def change(key):
        delta = 100 * (b[key] / a[key] - 1)
        return ('giảm ' if delta < 0 else 'tăng ') + number(abs(delta), 1) + '%'

    def bars(x, y, width, key, scale, formatter):
        for i, (row, color) in enumerate(((a, off), (b, on))):
            length = width * row[key] / scale
            rect(x, y + i*44, length, 29, color)
            label(x+length+14, y+23+i*44, formatter(row[key]), 23, color, True)

    rect(0, 0, 1600, 900, paper)
    rect(0, 0, 1600, 11, on)
    label(64, 68, 'HTTP CACHING PROXY     /     ĐO TRÊN LOOPBACK', 22, on, True)
    label(64, 133, 'Thời gian phản hồi trung bình ' + change('avg_ms'), 48, ink, True)
    label(64, 180, f"{rounds} vòng × 10 GET mỗi chế độ   ·   2 tài nguyên × 64 KiB   ·   Origin chờ {delay} ms mỗi GET", 25, gray)
    rect(64, 220, 25, 22, off)
    label(101, 240, 'No Cache', 23, ink, True)
    rect(285, 220, 25, 22, on)
    label(322, 240, 'Caching Proxy', 23, ink, True)
    rect(64, 270, 1472, 2, line)
    rect(819, 304, 2, 500, line)
    label(64, 330, 'Độ trễ đầu cuối (ms)', 32, ink, True)
    cap = max(row[k] for row in (a,b) for k in ('avg_ms','p50_ms','p95_ms'))
    for i, (key, name) in enumerate((('avg_ms','TB'),('p50_ms','p50'),('p95_ms','p95'))):
        y = 382 + i*139
        label(64, y+47, name, 27, ink, True)
        bars(150, y, 476, key, cap, number)
    label(870, 330, 'Dữ liệu HTTP từ origin (byte)', 31, ink, True)
    bars(872, 382, 456, 'origin_http_bytes', a['origin_http_bytes'], integer)
    label(872, 501, 'Tính cả header và body, ' + change('origin_http_bytes') + '.', 23, gray)
    rect(872, 533, 664, 2, line)
    label(872, 584, 'Kết quả khi bật cache', 30, ink, True)
    x = 872
    for key, color in [('hits',on),('revalidated',amber),('misses',off)]:
        w = 664 * b[key] / b['n']
        rect(x, 616, w-2 if w>2 else 0, 39, color)
        x += w
    for i, (key, color, name) in enumerate([('hits',on,'HIT cục bộ'),('revalidated',amber,'Xác thực 304'),('misses',off,'MISS')]):
        x = 872+i*226
        label(x, 709, number(100*b[key]/b['n'], 0)+'%', 36, color, True)
        label(x, 748, name, 23, ink)
        label(x, 782, f"{b[key]} / {b['n']} GET", 20, gray)
    rect(64, 814, 1472, 2, line)
    label(64, 864, 'HIT không gọi origin. Khi nhận 304, proxy vẫn chờ origin xác nhận rồi dùng lại body trên đĩa.', 23, gray)
    items.append('</g></svg>')
    return '\n'.join(items)


if __name__ == '__main__':
    path = Path(sys.argv[1])
    info = json.loads(path.read_text(encoding='utf-8'))
    path.with_name('benchmark.svg').write_text(
        chart(info['summary'], info['rounds'], info['delay_ms']), encoding='utf-8')
