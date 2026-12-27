"""The real pictures a film may show (a product's photos from its page, the person's own pictures): made safe and light, named photo1.jpg ... and
described to the director; scenes show them with the kit's <Photo>."""
from __future__ import annotations

import hashlib
import io
from pathlib import Path

from PIL import Image, ImageOps

MAX_PHOTOS = 8
MAX_CLIPS = 6                    # moving clips (clip1.mp4 ...) the film may play with <Clip>
MAX_SIDE = 1600
MIN_SIDE = 300
MAX_BYTES = 20 * 1024 * 1024


# ── one ground colour: a character pose/clip whose flat ground drifted from the film's backdrop (the video model shifts colour a little) gets a
# per-channel gain so its ground lands exactly on the backdrop colour; the character keeps its look (the shift is a few percent)

def _hex(colour: str) -> tuple[int, int, int] | None:
    colour = str(colour or "").strip().lstrip("#")
    return tuple(int(colour[i:i + 2], 16) for i in (0, 2, 4)) if len(colour) == 6 else None


def _border(rgb: Image.Image) -> tuple[int, int, int]:
    small = rgb.convert("RGB").resize((64, 112))
    px = small.load()
    w, h = small.size
    pts = [px[x, y] for x in range(w) for y in (0, 1, h - 1)] + [px[x, y] for y in range(h) for x in (0, 1, w - 2, w - 1)]
    return tuple(sorted(c[i] for c in pts)[len(pts) // 2] for i in range(3))


def _gains(actual, target) -> tuple[float, float, float] | None:
    if not target or max(abs(a - t) for a, t in zip(actual, target)) <= 3:
        return None
    gains = tuple(max(0.8, min(1.25, t / max(1, a))) for a, t in zip(actual, target))
    return gains


def match_ground(image: Image.Image, ground: str) -> Image.Image:
    gains = _gains(_border(image), _hex(ground))
    if not gains:
        return image
    bands = [band.point(lambda v, g=g: min(255, round(v * g))) for band, g in zip(image.convert("RGB").split(), gains)]
    return Image.merge("RGB", bands)


def character_box(frames: list[Image.Image]) -> tuple[int, int, int, int] | None:
    """The character's box in pictures shot on a flat ground (every frame of a clip together), with a little ground around it: the empty ground
    the image model leaves around the character is cut away so the character fills the box the scene gives it. None = nothing worth cutting."""
    from PIL import ImageChops
    union = None
    for frame in frames:
        rgb = frame.convert("RGB")
        diff = ImageChops.difference(rgb, Image.new("RGB", rgb.size, _border(rgb))).convert("L").point(lambda v: 255 if v > 14 else 0)
        small = diff.resize((max(1, rgb.width // 4), max(1, rgb.height // 4)))
        union = small if union is None else ImageChops.lighter(union, small)
    if union is None:
        return None
    w, h = union.size
    px = union.load()
    rows = [y for y in range(h) if sum(1 for x in range(w) if px[x, y]) >= max(2, w * 0.02)]
    if not rows:
        return None
    y0, y1 = rows[0], rows[-1] + 1
    upper = y0 + max(1, int((y1 - y0) * 0.75))       # the width from the body, not the floor shadow that runs across the whole picture
    cols = [x for x in range(w) if sum(1 for y in range(y0, upper) if px[x, y]) >= max(2, (upper - y0) * 0.02)]
    if not cols:
        return None
    x0, x1 = cols[0], cols[-1] + 1
    W, H = frames[0].size
    sx, sy = W / w, H / h
    bw, bh = (x1 - x0) * sx, (y1 - y0) * sy
    left, right = max(0, int(x0 * sx - bw * 0.16)), min(W, int(x1 * sx + bw * 0.16))
    top, bottom = max(0, int(y0 * sy - bh * 0.12)), min(H, int(y1 * sy + bh * 0.05))
    left, top = left - left % 2, top - top % 2
    right, bottom = right - (right - left) % 2, bottom - (bottom - top) % 2
    if (right - left) * (bottom - top) > 0.9 * W * H or right - left < W * 0.3 or bottom - top < H * 0.3:
        return None
    return left, top, right, bottom


def match_clip(source: Path, target: Path, ground: str) -> tuple[int, int] | None:
    """Writes the clip with its ground moved onto `ground` and the empty ground around the character cut away; returns its size, or None
    (nothing written) when it needs neither or could not be read."""
    import subprocess
    try:
        # read as the browser does (untagged video = BT.709), write tagged BT.709: otherwise the ground lands a few levels off on screen
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(source), "-vf", "fps=2,scale=in_color_matrix=bt709,format=rgb24",
                              "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, timeout=120, check=True).stdout
        mark = b"\x89PNG"
        frames = [Image.open(io.BytesIO(mark + part)) for part in raw.split(mark)[1:]]
        if not frames:
            return None
        gains = _gains(_border(frames[0]), _hex(ground))
        box = character_box(frames)
        if not gains and not box:
            return None
        steps = ["scale=in_color_matrix=bt709,format=rgb24"]
        if box:
            left, top, right, bottom = box
            steps.append(f"crop={right - left}:{bottom - top}:{left}:{top}")
        if gains:
            r, g, b = gains
            steps.append(f"lutrgb=r='clip(val*{r:.4f},0,255)':g='clip(val*{g:.4f},0,255)':b='clip(val*{b:.4f},0,255)'")
        steps.append("scale=out_color_matrix=bt709,format=yuv420p")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(source), "-vf", ",".join(steps), "-colorspace", "bt709", "-color_primaries", "bt709",
                        "-color_trc", "bt709", "-color_range", "tv", "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "copy", str(target)],
                       capture_output=True, timeout=300, check=True)
        if not (target.is_file() and target.stat().st_size > 10_000):
            return None
        return (box[2] - box[0], box[3] - box[1]) if box else frames[0].size
    except Exception:
        target.unlink(missing_ok=True)
        return None


def stage(items: list[dict], folder: Path) -> list[dict]:
    """items: [{"file": path, "alt": text}] in priority order. Returns rows {name, w, h, alt, source} for the pictures that could be used."""
    folder.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    seen: set[str] = set()
    clips = 0
    for item in items:
        source = Path(str(item.get("file", "")))
        if source.suffix.lower() == ".mp4":                    # a moving clip: copied as it is
            try:
                ok = source.is_file() and 10_000 < source.stat().st_size <= 60 * 1024 * 1024
            except OSError:
                ok = False
            if ok and clips < MAX_CLIPS:
                clips += 1
                name = f"clip{clips}.mp4"
                size = match_clip(source, folder / name, item["ground"]) if item.get("ground") else None
                if not size:
                    (folder / name).write_bytes(source.read_bytes())
                    size = (720, 1280)
                rows.append({"name": name, "kind": "video", "w": size[0], "h": size[1], "alt": str(item.get("alt", ""))[:160], "source": str(folder / name)})
            continue
        if sum(1 for r in rows if r.get("kind") != "video") >= MAX_PHOTOS:
            continue
        try:
            if not source.is_file() or source.stat().st_size > MAX_BYTES:
                continue
            with Image.open(io.BytesIO(source.read_bytes())) as image:
                if getattr(image, "n_frames", 1) != 1:
                    image.seek(0)
                image = ImageOps.exif_transpose(image)
                rgba = image.convert("RGBA")
                flat = Image.new("RGB", rgba.size, (255, 255, 255))
                flat.paste(rgba, mask=rgba.getchannel("A"))
        except (OSError, ValueError):
            continue
        if item.get("ground"):
            flat = match_ground(flat, item["ground"])
            if (box := character_box([flat])):
                flat = flat.crop(box)
        if min(flat.size) < MIN_SIDE:
            continue
        if max(flat.size) > MAX_SIDE:
            scale = MAX_SIDE / max(flat.size)
            flat = flat.resize((max(1, round(flat.width * scale)), max(1, round(flat.height * scale))), Image.LANCZOS)
        digest = hashlib.sha1(flat.resize((16, 16)).tobytes()).hexdigest()      # the same picture twice (a thumbnail and its big version) is used once
        if digest in seen:
            continue
        seen.add(digest)
        name = f"photo{sum(1 for r in rows if r.get('kind') != 'video') + 1}.jpg"
        target = folder / name
        flat.save(target, format="JPEG", quality=88, optimize=True)
        rows.append({"name": name, "w": flat.width, "h": flat.height, "alt": str(item.get("alt", ""))[:160], "source": str(target)})
    return rows


def listing(rows: list[dict]) -> str:
    return "\n".join((f"- photos/{r['name']}: a 5 s MOVING CLIP, {r['w']}x{r['h']} (play it with <Clip>, not <Photo>)" if r.get("kind") == "video" else
                      f"- photos/{r['name']}: {r['w']}x{r['h']} ({'portrait' if r['h'] > r['w'] * 1.1 else 'landscape' if r['w'] > r['h'] * 1.1 else 'square'})")
                     + (f", alt: {r['alt']}" if r.get("alt") else "") for r in rows)


def sheet(rows: list[dict], path: Path) -> Path | None:
    """One image with every picture in a numbered tile, so the director can SEE what each one shows."""
    rows = [r for r in rows if r.get("kind") != "video"]
    if not rows:
        return None
    from PIL import ImageDraw
    tile, label = 360, 28
    cols = min(4, len(rows))
    lines = (len(rows) + cols - 1) // cols
    canvas = Image.new("RGB", (cols * tile, lines * (tile + label)), "white")
    draw = ImageDraw.Draw(canvas)
    for i, row in enumerate(rows):
        x, y = (i % cols) * tile, (i // cols) * (tile + label)
        draw.text((x + 6, y + 6), row["name"], fill="black")
        with Image.open(row["source"]) as image:
            canvas.paste(ImageOps.contain(image.convert("RGB"), (tile - 8, tile - 4), Image.LANCZOS), (x + 4, y + label))
    path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(path, format="JPEG", quality=85)
    return path
