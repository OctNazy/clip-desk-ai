"""Clip edges, moving captions to a new cut, and the vertical 1080x1920 frame."""
import math

from .config import FPS, OUT_H, OUT_W

HEADER = 240        # title bar at the top


def bounded_parts(parts, start, end, duration):
    """Move the outer edges but keep the pauses that were cut inside."""
    if not (0 <= start < end <= duration + .001):
        raise ValueError(f'The edges must be between 0 and {duration:.2f} s.')
    spans = [list(p) for p in parts]
    spans[0][0] = min(start, spans[0][0])
    spans[-1][1] = max(end, spans[-1][1])
    result = [[max(start, a), min(end, b)] for a, b in spans if min(end, b) > max(start, a)]
    if not result or sum(b - a for a, b in result) < .3:
        raise ValueError('At least 0.3 s must remain between the edges.')
    return result


def move_cues(cues, before, after):
    """Carry hand-corrected captions from the old cut to the new one through the source timeline."""
    mapped, offset = [], 0
    for a, b in before:
        for x, y, text in cues:
            left, right = max(x, offset), min(y, offset + b - a)
            if right > left:
                mapped.append((a + left - offset, a + right - offset, text))
        offset += b - a
    result, offset = [], 0
    for a, b in after:
        for x, y, text in mapped:
            left, right = max(a, x), min(b, y)
            if right - left >= .015:
                result.append([round(offset + left - a, 3), round(offset + right - a, 3), text])
        offset += b - a
    return result


def validate(layout):
    for name in ('top', 'bottom'):
        x, y, w, h = layout[name]
        if not (all(math.isfinite(n) for n in (x, y, w, h)) and min(x, y) >= 0 and min(w, h) >= .03
                and x + w <= 1.00001 and y + h <= 1.00001):
            raise ValueError('Both areas must fit inside the frame.')


def layout_filters(layout, header=False):
    """ffmpeg filters from [cut] to [out].

    No layout: the whole frame over its own blurred copy. With a layout: two areas of the source stacked,
    for example a webcam above a screen recording."""
    height = OUT_H - (HEADER if header else 0)
    output = 'body' if header else 'out'
    finish = [f'[body]pad={OUT_W}:{OUT_H}:0:{HEADER}:black[out]'] if header else []
    if not layout:
        small = f'{OUT_W // 4}:{OUT_H // 4}'
        return [f'[cut]fps={FPS},split=2[fg][bg]',
                f'[bg]scale={small}:force_original_aspect_ratio=increase,crop={small},boxblur=9,scale={OUT_W}:{height}[back]',
                f'[fg]scale={OUT_W}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2[front]',
                f'[back][front]overlay=(W-w)/2:(H-h)/2,setsar=1,format=yuv420p[{output}]'] + finish
    validate(layout)
    top_h = round(height * .325 / 2) * 2
    filters = [f'[cut]fps={FPS},split=2[src_top][src_bottom]']
    for name, h_out in (('top', top_h), ('bottom', height - top_h)):
        x, y, w, h = layout[name]
        filters.append(f'[src_{name}]crop=trunc(iw*{w:.7f}/2)*2:trunc(ih*{h:.7f}/2)*2:iw*{x:.7f}:ih*{y:.7f},'
                       f'scale={OUT_W}:{h_out}:force_original_aspect_ratio=increase,crop={OUT_W}:{h_out},setsar=1[{name}]')
    return filters + [f'[top][bottom]vstack,format=yuv420p[{output}]'] + finish
