"""Cinetic-directed, data-backed launch film. Python + Pillow + NumPy + OpenCV + FFmpeg.

python promo/render.py --format landscape
python promo/render.py --format portrait
python promo/render.py --format landscape --proof
"""

import argparse
import json
import math
import subprocess
import wave
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageSequence

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"
OUT = HERE / "output"
OUT.mkdir(exist_ok=True)
DATA = json.loads((ASSETS / "proof.json").read_text(encoding="utf-8"))
BG, INK, MUTED = "#f6f3ed", "#202821", "#637067"
GREEN, PALE, RED, LINE = "#17764c", "#d9ecdd", "#c34f37", "#d9ded5"
FPS, SECONDS = 60, 28


@lru_cache(maxsize=60)
def font(size, bold=False):
    return ImageFont.truetype("C:/Windows/Fonts/seguisb.ttf" if bold else "C:/Windows/Fonts/segoeui.ttf", size)


def ease(x):
    x = max(0, min(1, x))
    return 1 - (1 - x) ** 3


def text(im, xy, value, size=52, color=INK, bold=False, anchor="mm"):
    ImageDraw.Draw(im).text(xy, value, fill=color, font=font(size, bold), anchor=anchor)


def box(im, bounds, fill="white", radius=24, outline=None, width=2):
    ImageDraw.Draw(im).rounded_rectangle(tuple(int(v) for v in bounds), radius, fill, outline, width)


def paste(im, source, xy, width=None):
    if width:
        source = source.resize((int(width), int(source.height * width / source.width)), Image.Resampling.LANCZOS)
    im.paste(source, (int(xy[0]), int(xy[1])), source if source.mode == "RGBA" else None)


class Sprite:
    def __init__(self, name):
        gif = Image.open(ASSETS / "sprites" / (name + ".gif"))
        self.frames, self.ends = [], []
        elapsed = 0
        for frame in ImageSequence.Iterator(gif):
            self.frames.append(frame.convert("RGBA"))
            elapsed += frame.info.get("duration", 80) / 1000
            self.ends.append(elapsed)
        self.duration = elapsed

    def at(self, t):
        index = int(np.searchsorted(self.ends, t % self.duration, side="right"))
        return self.frames[min(index, len(self.frames) - 1)]


SPRITES = {name: Sprite(name) for name in ("incineroar", "rillaboom")}


def sprite(im, name, cx, bottom, t, width):
    frame = SPRITES[name].at(t)
    height = frame.height * width / frame.width
    paste(im, frame, (cx - width / 2, bottom - height), width)


def soundtrack():
    """An original 28-second synth cue, composed for this edit; no sampled music."""
    rate = 48000
    sound = np.zeros((int(SECONDS * rate), 2), dtype=np.float64)
    rng = np.random.default_rng(120)

    def add(at, value, pan=0):
        start = round(at * rate)
        n = min(len(value), len(sound) - start)
        if n > 0:
            sound[start:start+n, 0] += value[:n] * (1 - pan * .3)
            sound[start:start+n, 1] += value[:n] * (1 + pan * .3)

    beat = .5
    chords = [(146.83, 220, 293.66), (130.81, 196, 261.63), (174.61, 261.63, 349.23), (196, 293.66, 392)]
    for i in range(50):
        at = i * beat
        chord = chords[(i // 8) % len(chords)]
        x = np.arange(int(.8 * rate)) / rate
        note = chord[i % 3] * (2 if i % 4 == 3 else 1)
        tone = (np.sin(2*np.pi*note*x) + .24*np.sin(4*np.pi*note*x)) * np.exp(-x*6) * np.minimum(x*180, 1)
        add(at, .12*tone, (-1 if i % 2 else 1)*.4)
        x = np.arange(int(.24 * rate)) / rate
        kick = np.sin(2*np.pi*(48*x + 4*(1-np.exp(-x*24)))) * np.exp(-x*18)
        if i % 2 == 0:
            add(at, kick*.2)
        noise = rng.standard_normal(len(x))
        if i % 4 == 2:
            add(at, noise*np.exp(-x*40)*.024)
        add(at+.25, noise*np.exp(-x*140)*.014, .5)
    for at in (3, 6, 10, 13, 20, 24):
        x = np.arange(int(.8*rate))/rate
        add(at, .07*np.sin(2*np.pi*(660*x+120*x*x))*np.exp(-x*7))
    x = np.arange(int(3*rate))/rate
    add(24.5, sum(np.sin(2*np.pi*f*x) for f in (146.83, 220, 293.66))*.055*np.exp(-x*2))
    sound *= np.minimum(np.arange(len(sound))/rate/.015, 1)[:, None]
    sound *= np.minimum((len(sound)-np.arange(len(sound)))/rate/1.4, 1)[:, None]
    sound = np.clip(sound, -.95, .95)
    path = OUT / "score.wav"
    with wave.open(str(path), "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes((sound*32767).astype("<i2").tobytes())
    return path


class Film:
    def __init__(self, portrait=False):
        self.portrait = portrait
        self.w, self.h = (1080, 1920) if portrait else (1920, 1080)
        self.video = cv2.VideoCapture(str(ASSETS / "recalculation.webm"))
        self.video_rate = self.video.get(cv2.CAP_PROP_FPS)
        self.video_frames = self.video.get(cv2.CAP_PROP_FRAME_COUNT)
        self.video_frame = -1
        self.last_image = Image.open(ASSETS / "before.png").convert("RGB")

    def live(self, t):
        index = min(int(max(0, t)*self.video_rate), int(self.video_frames)-1)
        if index < self.video_frame:
            self.video.set(cv2.CAP_PROP_POS_FRAMES, 0)
            self.video_frame = -1
        while self.video_frame < index:
            ok, frame = self.video.read()
            if not ok:
                break
            self.last_image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            self.video_frame += 1
        return self.last_image

    def frame(self, t):
        w, h, p = self.w, self.h, self.portrait
        im = Image.new("RGB", (w, h), BG)
        text(im, (62, 60), "VGC MCP", 32, GREEN, True, "lm")
        text(im, (w-62, 60), "FOR CLAUDE", 22, MUTED, anchor="rm")
        ImageDraw.Draw(im).line((62, 100, w-62, 100), fill=LINE, width=2)
        cy = 760 if p else 485
        if t < 3:
            text(im, (w/2, 210 if p else 200), "Survive the next hit.", 66 if p else 76)
            gap = 250 if p else 470
            hit = math.sin(min(1, max(0, (t-.6)/.5))*math.pi)*30
            sprite(im, "incineroar", w/2-gap+hit, cy+180, t, 330 if p else 390)
            sprite(im, "rillaboom", w/2+gap+hit*.15, cy+180, t, 350 if p else 330)
            text(im, (w/2, cy+240), "Flare Blitz", 34, RED, True)
            bar_y = cy+325
            box(im, (w*.18, bar_y, w*.82, bar_y+28), LINE, 14)
            amount = 1-ease((t-.35)/1.2)
            if amount > .005:
                box(im, (w*.18, bar_y, w*.18+w*.64*amount, bar_y+28), RED, 14)
            text(im, (w/2, bar_y+94), "108.2–128.5% damage", 44, RED, True)
            text(im, (w/2, bar_y+150), "This spread gets knocked out.", 30, MUTED)
        elif t < 6:
            text(im, (w/2, 310 if p else 245), "Ask Claude.", 74)
            bx, by = (90, 570) if p else (360, 370)
            bw = w-2*bx
            box(im, (bx, by, bx+bw, by+240), "#e9e6df", 34)
            text(im, (w/2, by+85), "Find Rillaboom a spread", 49 if p else 57)
            text(im, (w/2, by+157), "that survives Flare Blitz.", 49 if p else 57)
            sprite(im, "rillaboom", w/2, by+650 if p else 920, t, 280)
            text(im, (w/2, 1490 if p else 1000), "VGC MCP handles the calculation.", 33, MUTED)
        elif t < 10:
            text(im, (w/2, 265 if p else 210), "It compares natures.", 67)
            labels = [("Careful", 63), ("Impish", 44)]
            by = 580 if p else 365
            for i, (name, cost) in enumerate(labels):
                yy = by+i*180
                x, bw = (100, 880) if p else (380, 1160)
                text(im, (x, yy-30), name, 39, GREEN if i else MUTED, True, "lm")
                box(im, (x, yy+10, x+bw, yy+65), LINE, 14)
                width = bw*cost/66*ease((t-6-i*.25)/.8)
                if width > 2:
                    box(im, (x, yy+10, x+width, yy+65), GREEN if i else "#b7bfb4", 14)
                text(im, (x+bw, yy-30), str(cost)+" points", 39, GREEN if i else MUTED, True, "rm")
            text(im, (w/2, by+410), "19 fewer points for the same goal", 43 if p else 48, GREEN, True)
            text(im, (w/2, by+480), "Minimum bulk for 15 of 16 damage rolls", 27, MUTED)
            text(im, (w/2, by+530), "Then spare points add more protection.", 29, MUTED)
        elif t < 13:
            text(im, (w/2, 235 if p else 200), "Built for this hit.", 72)
            sprite(im, "rillaboom", w/2 if p else 580, 900 if p else 800, t, 460 if p else 380)
            x, y = (170, 1040) if p else (1080, 375)
            text(im, (x, y), "Impish Rillaboom", 47, GREEN, True, "lm")
            for i, (label, value) in enumerate((("HP", 32), ("Defense", 32), ("Sp. Defense", 2))):
                yy = y+105+i*105
                text(im, (x, yy), label, 33, MUTED, anchor="lm")
                text(im, (x+600, yy), str(value), 48, INK, True, "rm")
                ImageDraw.Draw(im).line((x, yy+43, x+600, yy+43), fill=LINE, width=2)
            text(im, (w/2, 1640 if p else 980), "66 Stat Points. A clear reason for every choice.", 29, MUTED)
        elif t < 20:
            text(im, (w/2, 200 if p else 175), "Check the damage.", 70)
            live = self.live(t-13)
            if p:
                paste(im, live, (110, 370), 860)
                text(im, (w/2, 1500), "Real calculator. Real recalculation.", 32, GREEN)
            else:
                paste(im, live, (180, 245), 640)
                text(im, (1330, 425), "Your spread.", 60)
                text(im, (1330, 510), "Checked in the card.", 53)
                text(im, (1330, 680), "76.3–90.8%" if t > 18 else "Flare Blitz", 65, GREEN, True)
                text(im, (1330, 775), "Actual VGC MCP card recording", 27, MUTED)
                text(im, (1330, 825), "Local server • Champions rules", 25, MUTED)
        elif t < 24:
            text(im, (w/2, 230 if p else 195), "Every roll. Still standing.", 60 if p else 70)
            sprite(im, "rillaboom", w/2, 890 if p else 680, t, 390 if p else 300)
            yy = 1000 if p else 760
            for i in range(16):
                x = w/2 - 15*22 + i*44
                filled = t-20 > i*.035
                ImageDraw.Draw(im).ellipse((x-14, yy-14, x+14, yy+14), fill=GREEN if filled else LINE)
            text(im, (w/2, yy+86), "158–188 damage / 207 HP", 43, GREEN, True)
            text(im, (w/2, yy+150), "Survives all 16 rolls in this matchup", 30, MUTED)
            text(im, (w/2, 1560 if p else 1005), "Full HP • no crit, weather, screens or support boosts", 25, MUTED)
        else:
            y = 580 if p else 330
            text(im, (w/2, y), "VGC MCP", 96 if p else 104, GREEN, True)
            text(im, (w/2, y+115), "Your VGC coach in Claude.", 50 if p else 57)
            text(im, (w/2, y+245), "Ask. Optimize. Check.", 42, MUTED)
            box(im, (w/2-395, y+345, w/2+395, y+435), GREEN, 22)
            text(im, (w/2, y+388), "github.com/MSS23/vgc-mcp", 35, "white", True)
            if t < 26.5:
                sprite(im, "incineroar", w/2-180, 1560 if p else 1020, t, 130)
                sprite(im, "rillaboom", w/2+180, 1560 if p else 1020, t, 145)
            else:
                sprite(im, "incineroar", w/2-180, 1560 if p else 1020, 26.5, 130)
                sprite(im, "rillaboom", w/2+180, 1560 if p else 1020, 26.5, 145)
        if t < 24:
            text(im, (w/2, h-35), "VGC MCP 1.2.0  /  Champions damage & spread optimization", 20, MUTED)
        return im


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--format", choices=["landscape", "portrait"], default="landscape")
    parser.add_argument("--proof", action="store_true")
    args = parser.parse_args()
    film = Film(args.format == "portrait")
    if args.proof:
        for t in (.8, 4, 7.8, 11, 18.8, 22, 26):
            film.frame(t).save(OUT / f"{args.format}-{t}.png")
        return
    score = soundtrack()
    movie = OUT / f"vgc-mcp-1.2.0-{args.format}.mp4"
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{film.w}x{film.h}",
           "-r", str(FPS), "-i", "-", "-i", str(score), "-c:v", "libx264", "-threads", "2", "-preset", "fast",
           "-crf", "19", "-pix_fmt", "yuv420p", "-vf",
           "scale=in_range=full:out_range=tv:out_color_matrix=bt709,setsar=1,setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709",
           "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
           "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-af", "loudnorm=I=-15:TP=-4:LRA=7,alimiter=limit=0.63:level=false",
           "-movflags", "+faststart", "-shortest", str(movie)]
    process = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for i in range(SECONDS*FPS):
            process.stdin.write(film.frame(i/FPS).tobytes())
            if i % (FPS*5) == 0:
                print(f"{args.format}: {i/FPS:.0f}/{SECONDS}s", flush=True)
    finally:
        process.stdin.close()
    if process.wait():
        raise SystemExit("Encoding failed")
    print(movie)


if __name__ == "__main__":
    main()
