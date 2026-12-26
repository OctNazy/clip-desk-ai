"""Captions and the title bar are drawn as PNG images, so ffmpeg needs no text support."""
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .config import FPS, OUT_W, font_file
from .layout import HEADER

CAPTION_H = 120
CAPTION_Y = 1320


def title_image(text, destination):
    text = ' '.join(text.split())
    if not text or len(text) > 100:
        raise ValueError('The title must be 1-100 characters long.')
    image = Image.new('RGBA', (OUT_W, HEADER), (10, 12, 16, 235))
    draw = ImageDraw.Draw(image)
    fontfile, max_w = font_file(), 960
    for size in range(66, 31, -1):
        font = ImageFont.truetype(fontfile, size)
        lines = ['']
        for word in text.split():
            trial = (lines[-1] + ' ' + word).strip()
            if draw.textlength(trial, font=font) > max_w and lines[-1]:
                lines.append(word)
            else:
                lines[-1] = trial
        if len(lines) <= 2 and all(draw.textlength(line, font=font) <= max_w for line in lines):
            break
    else:
        raise ValueError('Shorten the title so that it fits on two lines.')
    draw.multiline_text((OUT_W // 2, HEADER // 2), '\n'.join(lines), anchor='mm', align='center',
                        font=font, fill='white', spacing=12, stroke_width=1, stroke_fill='black')
    image.save(destination)


def cues_for(words, parts):
    """Source words -> captions on the clip timeline (up to about 27 characters or 2.2 s each)."""
    cues, offset = [], 0.0
    for left, right in parts:
        group = []
        for w in words:
            start, end, text = w[0], w[1], w[2]
            if left <= (start + end) / 2 < right:
                a = round(offset + max(0, start - left), 3)
                b = round(offset + min(end, right) - left, 3)
                if b <= a:
                    continue
                if group and (a - group[-1][1] > .45 or b - group[0][0] > 2.2
                              or len(' '.join(g[2] for g in group) + ' ' + text) > 27):
                    cues.append([group[0][0], group[-1][1], ' '.join(g[2] for g in group)])
                    group = []
                group.append((a, b, text))
                if text.endswith(('.', '!', '?', '…')):
                    cues.append([group[0][0], b, ' '.join(g[2] for g in group)])
                    group = []
        if group:
            cues.append([group[0][0], group[-1][1], ' '.join(g[2] for g in group)])
        offset += right - left
    return cues


def stamp(seconds):
    seconds, ms = divmod(round(seconds * 1000), 1000)
    minutes, s = divmod(seconds, 60)
    h, m = divmod(minutes, 60)
    return f'{h:02}:{m:02}:{s:02},{ms:03}'


def to_srt(cues) -> str:
    return ''.join(f'{i}\n{stamp(a)} --> {stamp(b)}\n{text}\n\n' for i, (a, b, text) in enumerate(cues, 1))


def parse_srt(text, duration):
    def seconds(st):
        h, m, s, ms = map(int, re.split('[:,.]', st))
        if m >= 60 or s >= 60:
            raise ValueError('Check the minutes and seconds in the timecode.')
        return h * 3600 + m * 60 + s + ms / 1000
    cues = []
    for block in re.split(r'\n[ \t]*\n', text.strip().replace('\r\n', '\n')):
        if not block.strip():
            continue
        lines = block.splitlines()
        if len(lines) < 3 or not lines[0].strip().isdigit():
            raise ValueError('Every SRT block needs a number, timecodes and text.')
        ts = r'(\d{2}:\d{2}:\d{2}[,.]\d{3})'
        match = re.fullmatch(ts + r'\s*-->\s*' + ts, lines[1].strip())
        if not match:
            raise ValueError(f'Check the timecode in block {lines[0]}.')
        a, b = map(seconds, match.groups())
        if b <= a or b > duration + .04 or (cues and a < cues[-1][1]):
            raise ValueError(f'Block {lines[0]} is outside the clip or overlaps the block before it.')
        cues.append([a, b, ' '.join(lines[2:]).strip()])
    return cues


def overlay_input(cues, directory: Path) -> Path:
    """PNG files plus an ffconcat playlist: captions become one more video stream for the overlay filter."""
    fontfile = font_file()
    base_size = 63
    font = ImageFont.truetype(fontfile, base_size)
    blank = Image.new('RGBA', (OUT_W, CAPTION_H))
    blank.save(directory / 'blank.png')
    schedule = {0: 'blank.png'}
    for i, (a, b, text) in enumerate(cues):
        start, end = round(a * FPS), round(b * FPS)
        if end <= start:
            continue
        frame = blank.copy()
        draw = ImageDraw.Draw(frame)
        size, line_font = base_size, font
        while draw.textlength(text, font=line_font) > 900 and size > 1:
            size -= 1
            line_font = ImageFont.truetype(fontfile, size)
        draw.text((OUT_W // 2, CAPTION_H // 2), text, anchor='mm', font=line_font, fill='white',
                  stroke_width=4, stroke_fill='black')
        name = f'caption-{i}.png'
        frame.save(directory / name)
        schedule[start] = name
        schedule[end] = 'blank.png'
    frames = sorted(schedule)
    lines = ['ffconcat version 1.0']
    for i, t in enumerate(frames):
        lines += [f"file '{schedule[t]}'", f'option framerate {FPS}']
        if i + 1 < len(frames):
            lines.append(f'duration {(frames[i + 1] - t) / FPS:.9f}')
    playlist = directory / 'captions.ffconcat'
    playlist.write_text('\n'.join(lines) + '\n')
    return playlist
