"""Narrated-style vertical video (1080x1920, 60 fps): the NBA on offensive vs defensive rating, told beat by beat.

Run: python make_map_video.py [season]   -> nba_map.mp4 + nba_map_script.txt (timed voice-over script)
Live stats from nba.com; needs ffmpeg on PATH and Windows fonts. Voice-over: Piper, offline; get the voice once with
python -m piper.download_voices en_US-ljspeech-high --data-dir data/voice
"""
import datetime as dt
import io
import subprocess
import sys
import wave
from functools import lru_cache
from pathlib import Path

import requests
from nba_api.stats.endpoints import leaguedashteamstats, teamgamelogs
from PIL import Image, ImageDraw, ImageFont
from piper_tts import PiperVoice

import bodymap as bm
from make_gif import LOGO

W, H, FPS = 1080, 1920, 60
BG, PANEL, WHITE, GREY = (11, 15, 19), (20, 26, 34), (240, 243, 246), (139, 148, 158)
BLUE, YELLOW, GREEN, PINK = (64, 180, 255), (255, 216, 74), (52, 211, 110), (255, 140, 140)
L, T, R, B = 170, 540, 1020, 1225  # chart box


@lru_cache(None)
def font(size, name="arialbd.ttf"):
    return ImageFont.truetype(f"C:/Windows/Fonts/{name}", size)


def black(size):
    return font(size, "ariblk.ttf")


def rgba(c, a):
    return c + (round(255 * min(max(a, 0), 1)),)


def fetch_png(url, path):
    if not path.exists():
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
        r.raise_for_status()
        Image.open(io.BytesIO(r.content)).verify()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(r.content)
    return Image.open(path).convert("RGBA")


# ============================== data ==============================
def load(season):
    def get(**kw):
        d = leaguedashteamstats.LeagueDashTeamStats(season=season, timeout=60, **kw).get_data_frames()[0]
        nick = {full: n for n, full in bm.FULL.items()}
        d.index = d.TEAM_NAME.map(nick)
        assert len(d) == 30 and d.index.notna().all(), "expected the 30 NBA teams"
        return d

    t = get(measure_type_detailed_defense="Advanced")
    four = get(measure_type_detailed_defense="Four Factors")
    base = get(per_mode_detailed="PerGame")
    opp = get(measure_type_detailed_defense="Opponent", per_mode_detailed="PerGame")
    l5 = get(measure_type_detailed_defense="Advanced", last_n_games=5)
    t["OPP_EFG"], t["OPP_TOV"] = four.OPP_EFG_PCT, four.OPP_TOV_PCT
    t["EXTRA"], t["FG3A"] = base.FGA - opp.OPP_FGA, base.FG3A
    for c in ("OFF_RATING", "DEF_RATING", "NET_RATING", "W", "L"):
        t[c + "5"] = l5[c]
    log = teamgamelogs.TeamGameLogs(season_nullable=season, timeout=60).get_data_frames()[0].sort_values("GAME_DATE")
    streak = {}
    for name, x in log.groupby("TEAM_NAME"):
        wl = list(x.WL[::-1])
        streak[name] = next((i for i, w in enumerate(wl) if w != "W"), len(wl))
    t["STREAK"] = t.TEAM_NAME.map(streak)
    assert t.OFF_RATING.between(80, 140).all() and t.DEF_RATING.between(80, 140).all() and t.STREAK.notna().all()
    return t


def ordinal(n):
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def rank(t, team, col, low=False):
    return int(t[col].rank(ascending=low, method="min")[team])


def city(t, n):
    return t.TEAM_NAME[n].removesuffix(" " + ("Trail " if n == "Blazers" else "") + n)


# ============================== story ==============================
def beats(t):
    """One dict per beat: caption `say` plus what is on screen. Teams are picked by rule, so it stays true on later runs."""
    rec = lambda n: f"{t.W[n]}-{t.L[n]}"
    pct = t.W / (t.W + t.L)
    ao, ad = t.OFF_RATING.mean(), t.DEF_RATING.mean()
    off, net = t.OFF_RATING.idxmax(), t.NET_RATING.idxmax()
    winners = list(pct[pct >= 0.65].index)
    q = {"strong": t[(t.OFF_RATING >= ao) & (t.DEF_RATING <= ad)], "offense": t[(t.OFF_RATING >= ao) & (t.DEF_RATING > ad)],
         "defense": t[(t.OFF_RATING < ao) & (t.DEF_RATING <= ad)], "weak": t[(t.OFF_RATING < ao) & (t.DEF_RATING > ad)]}
    q = {k: list(v.index) for k, v in q.items()}
    used = {off, net}

    def pick(series, high=True):
        s = series.drop(labels=list(used), errors="ignore").sort_values(ascending=not high)
        used.add(s.index[0])
        return s.index[0]

    d1, d2, d3 = pick(t.DEF_RATING, False), pick(t.OPP_EFG, False), pick(t.OPP_TOV)
    mach = pick(t.EXTRA[t.W > t.L])
    horse = pick(t.NET_RATING5[t.W <= t.L])
    wild = pick(t.STREAK * 100 + t.NET_RATING5)
    top = list(pct.sort_values(ascending=False).index[:2])

    def stat(n, col, label, fmt, low=False, color=GREEN):
        return (t[col][n], fmt, label, f"#{rank(t, n, col, low)} in the NBA", color)

    def rk5(n, col, low=False):
        return int(t[col].rank(ascending=low, method="min")[n])

    card = lambda n, sub, stats: dict(logo=n, title=t.TEAM_NAME[n].upper(), sub=f"{rec(n)} · {sub}", stats=stats)
    club = dict(logo=None, title="THE DEFENSE CLUB", sub="THREE WAYS TO DEFEND", stats=[
        (t.DEF_RATING[d1], "{:.1f}", "DEF RATING", f"{d1} · #{rank(t, d1, 'DEF_RATING', True)}", GREEN),
        (100 * t.OPP_EFG[d2], "{:.1f}%", "OPP. EFG", f"{d2} · #{rank(t, d2, 'OPP_EFG', True)}", GREEN),
        (100 * t.OPP_TOV[d3], "{:.1f}%", "FORCED TOV", f"{d3} · #{rank(t, d3, 'OPP_TOV')}", GREEN)])

    s = [
        dict(say=f"The best offense in the NBA has lost {t.L[off]} games.", view="hook", lit=[off],
             hook=[("#1 OFFENSE", GREEN), (f"{t.L[off]} LOSSES", PINK)]),
        dict(say="Here is the whole league on one map.", view="map"),
        dict(say="Right means a better offense.", view="map"),
        dict(say="Up means a better defense.", view="map", avg=1),
        dict(say=f"{int(t.GP.median())} games in, and {len(winners)} teams already win at least 65% of their games.",
             view="map", lit=winners, badges=1, avg=1),
        dict(say=f"{len(q['strong'])} are above average at both ends.", view="map", lit=q["strong"], quad="strong", avg=1),
        dict(say=f"{len(q['offense'])} live with their offense.", view="map", lit=q["offense"], quad="offense", avg=1),
        dict(say=f"{len(q['defense'])} with their defense.", view="map", lit=q["defense"], quad="defense", avg=1),
        dict(say=f"And {len(q['weak'])} have neither, yet.", view="map", lit=q["weak"], quad="weak", avg=1),
        dict(say=f"The complete team? {city(t, net)}. {ordinal(rank(t, net, 'OFF_RATING'))} on offense, "
                 f"{ordinal(rank(t, net, 'DEF_RATING', True))} on defense, and the best net rating in the league.",
             view="map", lit=[net], avg=1, card=card(net, "THE COMPLETE TEAM", [
                 stat(net, "NET_RATING", "NET RATING", "{:+.1f}"), stat(net, "OFF_RATING", "OFF RATING", "{:.1f}"),
                 stat(net, "DEF_RATING", "DEF RATING", "{:.1f}", True), stat(net, "NET_RATING5", "NET · LAST 5", "{:+.1f}")])),
        dict(say=f"The {off} have the best offense, {ordinal(rank(t, off, 'TS_PCT'))} in true shooting, "
                 f"and they have won {t.STREAK[off]:.0f} straight.", view="map", lit=[off], avg=1,
             card=card(off, "THE BEST OFFENSE", [
                 stat(off, "OFF_RATING", "OFF RATING", "{:.1f}"),
                 (100 * t.TS_PCT[off], "{:.1f}%", "TRUE SHOOTING", f"#{rank(t, off, 'TS_PCT')} in the NBA", GREEN),
                 (100 * t.OREB_PCT[off], "{:.1f}%", "OFF. REBOUND", f"#{rank(t, off, 'OREB_PCT')} in the NBA", GREEN),
                 (t.STREAK[off], "{:.0f}", "WIN STREAK", "right now", GREEN)])),
        dict(say=f"Now the defense club. {city(t, d1)} allow the fewest points per possession.", view="map", lit=[d1], avg=1, card=club),
        dict(say=f"{city(t, d2)} force the toughest shots.", view="map", lit=[d1, d2], avg=1, card=club),
        dict(say=f"And the {d3} force turnovers: {ordinal(rank(t, d3, 'OPP_TOV'))} in the league.", view="map", lit=[d1, d2, d3], avg=1, card=club),
        dict(say=f"The {mach} only rank {ordinal(rank(t, mach, 'TS_PCT'))} in shooting. But they take "
                 f"{t.EXTRA[mach]:.0f} more shots than their opponents, every night.", view="map", lit=[mach], avg=1,
             card=card(mach, f"THE POSSESSION MACHINE · PACE #{rank(t, mach, 'PACE')}", [
                 (100 * t.TM_TOV_PCT[mach], "{:.1f}%", "TURNOVERS", f"#{rank(t, mach, 'TM_TOV_PCT', True)} fewest", GREEN),
                 (100 * t.OREB_PCT[mach], "{:.1f}%", "OFF. REBOUND", f"#{rank(t, mach, 'OREB_PCT')} in the NBA", GREEN),
                 (t.EXTRA[mach], "{:+.1f}", "EXTRA SHOTS", "vs opponents", GREEN),
                 stat(mach, "OFF_RATING", "OFF RATING", "{:.1f}")])),
        dict(say="Now switch to the last five games.", view="last5", avg=1),
        dict(say=f"The {horse} are {t.W[horse]} and {t.L[horse]} on the season. Last five: {t.W5[horse]} and {t.L5[horse]}, "
                 f"with the {ordinal(rk5(horse, 'NET_RATING5'))} best net rating in the league.", view="last5", lit=[horse], avg=1,
             card=card(horse, "THE DARK HORSE", [
                 (t.NET_RATING5[horse], "{:+.1f}", "NET · LAST 5", f"#{rk5(horse, 'NET_RATING5')} in the NBA", GREEN),
                 (t.OFF_RATING5[horse], "{:.1f}", "OFF · LAST 5", f"#{rk5(horse, 'OFF_RATING5')} in the NBA", GREEN),
                 (t.DEF_RATING5[horse], "{:.1f}", "DEF · LAST 5", f"#{rk5(horse, 'DEF_RATING5', True)} in the NBA", GREEN),
                 (t.W5[horse], f"{{:.0f}}-{t.L5[horse]}", "RECORD · LAST 5", "trending up", GREEN)])),
        dict(say=f"And the wild card? {city(t, wild)}. {t.STREAK[wild]:.0f} wins in a row, and "
                 f"{ordinal(rank(t, wild, 'FG3A'))} in three-point attempts.", view="last5", lit=[wild], avg=1,
             card=card(wild, "THE WILD CARD", [
                 (t.STREAK[wild], "{:.0f}", "WINS IN A ROW", "right now", GREEN),
                 stat(wild, "PACE", "PACE", "{:.1f}"), stat(wild, "FG3A", "3PA PER GAME", "{:.1f}")])),
        dict(say=f"At the top: the {top[0]} at {t.W[top[0]]} and {t.L[top[0]]}, the {top[1]} at {t.W[top[1]]} and {t.L[top[1]]}. "
                 "Two different recipes.", view="map", lit=top, avg=1,
             rows=[(n, f"{t.OFF_RATING[n]:.1f} OFF (#{rank(t, n, 'OFF_RATING')}) · {t.DEF_RATING[n]:.1f} DEF (#{rank(t, n, 'DEF_RATING', True)})"
                       f" · {100 * t.TS_PCT[n]:.1f}% TS · {rec(n)}") for n in top]),
        dict(say="So, where does your team sit? Follow for the next map.", view="map", lit=top, avg=1, outro=1),
    ]
    return s


# ============================== drawing ==============================
def dashed(d, p0, p1, fill, width=3, dash=16):
    n = max(1, int(max(abs(p1[0] - p0[0]), abs(p1[1] - p0[1])) // dash))
    for i in range(0, n, 2):
        d.line([tuple(a + (b - a) * k / n for a, b in zip(p0, p1)) for k in (i, i + 1)], fill=fill, width=width)


def rotated(img, text, xy, angle, fnt, fill):
    tile = Image.new("RGBA", (int(fnt.getlength(text)) + 8, int(fnt.size * 1.5)))
    ImageDraw.Draw(tile).text((tile.width / 2, tile.height / 2), text, font=fnt, fill=fill, anchor="mm")
    tile = tile.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
    img.paste(tile, (round(xy[0] - tile.width / 2), round(xy[1] - tile.height / 2)), tile)


def header(t, season):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    nba = fetch_png("https://a.espncdn.com/i/teamlogos/leagues/500/nba.png", Path("data/logos/nba.png"))
    nba = nba.crop(nba.getbbox())
    nba = nba.resize((round(nba.width * 90 / nba.height), 90), Image.Resampling.LANCZOS)
    img.paste(nba, (110, 140), nba)
    d.text((130 + nba.width, 185), "github.com/Medil11", font=font(36), fill=WHITE, anchor="lm")
    now = dt.date.today()
    d.text((110, 260), f"LEAGUE ANALYTICS · NBA · {season} · {now:%b} {now.day}".upper(), font=font(28), fill=BLUE)
    d.text((110, 305), "The NBA ", font=black(76), fill=WHITE)
    x = 110 + d.textlength("The NBA ", font=black(76))
    d.text((x, 305), "map", font=black(76), fill=BLUE)
    d.text((x + d.textlength("map", font=black(76)), 305), ",", font=black(76), fill=WHITE)
    d.text((110, 395), f"{int(t.GP.median())} games in", font=black(76), fill=WHITE)
    return img


def chart(img, xs, ys, ticks_o, ticks_d):
    img = img.copy()
    d = ImageDraw.Draw(img, "RGBA")
    d.rectangle([L, T, R, B], fill=PANEL, outline=(52, 60, 70), width=2)
    for i in range(1, 10):
        d.line([L + (R - L) * i / 10, T, L + (R - L) * i / 10, B], fill=(32, 40, 50), width=2)
        d.line([L, T + (B - T) * i / 10, R, T + (B - T) * i / 10], fill=(32, 40, 50), width=2)
    kx, ky = (R - L) * 0.38, (B - T) * 0.38
    d.polygon([(R - kx, T), (R, T), (R, T + ky)], fill=(30, 160, 90, 45))
    d.polygon([(L, B - ky), (L, B), (L + kx, B)], fill=(200, 60, 70, 50))
    dashed(d, (L, T), (R, B), (100, 110, 122))
    ang = -40
    rotated(img, "Positive Teams", (L + 232, T + 165), ang, font(24), GREEN)
    rotated(img, "Negative Teams", (L + 208, T + 193), ang, font(24), PINK)
    d = ImageDraw.Draw(img, "RGBA")
    for v in ticks_o:
        d.text((xs(v), B + 30), f"{v:.1f}", font=font(24), fill=GREY, anchor="mm")
    for v in ticks_d:
        d.text((L - 14, ys(v)), f"{v:.1f}", font=font(24), fill=GREY, anchor="rm")
    d.text(((L + R) / 2, B + 76), "Offensive Rating →", font=font(30), fill=BLUE, anchor="mm")
    rotated(img, "Defensive Rating →", (48, (T + B) / 2), 90, font(30), BLUE)
    return img


def main(season="2026-27"):
    t = load(season)
    story = beats(t)
    ao, ad = t.OFF_RATING.mean(), t.DEF_RATING.mean()
    span = max((t[[c, c + "5"]] - m).abs().max().max() for c, m in (("OFF_RATING", ao), ("DEF_RATING", ad))) + 1
    xs = lambda o: L + (o - ao + span) / (2 * span) * (R - L)
    ys = lambda v: T + (v - ad + span) / (2 * span) * (B - T)  # lower defensive rating = better = higher
    logos = {n: fetch_png(f"https://a.espncdn.com/i/teamlogos/nba/500-dark/{LOGO[n]}.png", Path(f"data/logos/dark_{LOGO[n]}.png")) for n in t.index}
    head = header(t, season)
    board = chart(head, xs, ys, [ao + span * i / 2 for i in range(-2, 3)], [ad + span * i / 2 for i in range(-2, 3)])
    centre = ((L + R) / 2, (T + B) / 2)

    @lru_cache(maxsize=6000)
    def icon(n, size, alpha, ring):
        big = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
        ImageDraw.Draw(big).ellipse([4, 4, 251, 251], fill=(30, 37, 48, 255), outline=(64, 180, 255, 25 * ring + 4) if ring else (55, 65, 78, 255),
                                    width=12 if ring else 5)
        big.alpha_composite(logos[n].resize((180, 180), Image.Resampling.LANCZOS), (38, 38))
        im = big.resize((size, size), Image.Resampling.LANCZOS)
        im.putalpha(im.getchannel("A").point(lambda v: v * alpha // 20))
        return im

    def put(img, n, x, y, size, alpha=1.0, ring=0.0):
        a = round(alpha * 20)
        if a > 0 and size >= 2:
            im = icon(n, round(size), a, round(ring * 10))
            img.paste(im, (round(x - im.width / 2), round(y - im.height / 2)), im)

    # voice first: each beat lasts as long as its spoken line, so picture and sound cannot drift
    voice = PiperVoice.load("data/voice/en_US-ljspeech-high.onnx")
    rate, audio = voice.config.sample_rate, bytearray()
    for i, b in enumerate(story):
        speech = b"".join(chunk.audio_int16_bytes for chunk in voice.synthesize(b["say"]))
        said = len(speech) / 2 / rate
        b["frames"] = round((said + (0.9 if i == 0 else 0.4)) * FPS)  # the first beat also has to show its two hook lines
        audio += speech + bytes(2 * (round(b["frames"] * rate / FPS) - len(speech) // 2))
        words = b["say"].split()
        # shortcut: word times are estimated from word length; use phoneme alignments if captions visibly lag
        dur = [3 + len(w) + (5 if w[-1] in ".?!:," else 0) + (6 if any(c.isdigit() for c in w) else 0) for w in words]
        b["words"], b["ends"] = words, [said * sum(dur[: j + 1]) / sum(dur) for j in range(len(dur))]
    with wave.open("data/voice/nba_map.wav", "wb") as w:
        w.setparams((1, 2, rate, 0, "NONE", ""))
        w.writeframes(audio)

    state = {}

    def ease(key, target, start=None, k=0.085):
        """Every moving value glides toward its target: that is the whole animation system."""
        v = state.get(key, target if start is None else start)
        state[key] = v = v + (target - v) * k
        return v

    ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
                           "-i", "-", "-i", "data/voice/nba_map.wav", "-af", "loudnorm=I=-16:TP=-1.5", "-ar", "48000", "-c:a", "aac", "-b:a", "192k",
                           "-c:v", "libx264", "-preset", "medium", "-pix_fmt", "yuv420p", "-crf", "18", "nba_map.mp4"],
                          stdin=subprocess.PIPE)
    total, lines, prev_card = 0.0, [], None
    for bi, b in enumerate(story):
        lines.append(f"[{int(total // 60)}:{total % 60:04.1f}] {b['say']}")
        total += b["frames"] / FPS
        lit, view, c = b.get("lit", []), b["view"], b.get("card")
        key = c["title"] if c else None
        if key != prev_card:
            state.pop("card", None)
            state.pop("age", None)
            prev_card = key
        for f in range(b["frames"]):
            sec = f / FPS
            a_chart = ease("chart", 0 if view == "hook" else 1, 0, 0.06)
            img = head.copy() if a_chart < 0.01 else board.copy() if a_chart > 0.99 else Image.blend(head, board, a_chart)
            d = ImageDraw.Draw(img, "RGBA")

            a = ease("avg", b.get("avg", 0), 0)
            if a > 0.02:
                dashed(d, (xs(ao), T), (xs(ao), B), rgba(WHITE, 0.65 * a))
                dashed(d, (L, ys(ad)), (R, ys(ad)), rgba(WHITE, 0.65 * a))
                d.text((xs(ao), T - 22), f"Ø {ao:.1f}", font=font(24), fill=rgba(WHITE, a), anchor="mm")
                d.text((R - 8, ys(ad) - 18), f"Ø {ad:.1f}", font=font(24), fill=rgba(WHITE, a), anchor="rm")
            quads = {"strong": (xs(ao), T, R, ys(ad), GREEN, "Strong offense\nStrong defense", "rt"),
                     "offense": (xs(ao), ys(ad), R, B, BLUE, "Strong offense\nWeak defense", "rb"),
                     "defense": (L, T, xs(ao), ys(ad), BLUE, "Weak offense\nStrong defense", "lt"),
                     "weak": (L, ys(ad), xs(ao), B, PINK, "Weak offense\nWeak defense", "lb")}
            for name, (x0, y0, x1, y1, col, label, corner) in quads.items():
                on = ease("q" + name, 1 if b.get("quad") == name else 0, 0)
                seen = ease("l" + name, 1 if any(s.get("quad") for s in story[: bi + 1]) and view != "hook" else 0, 0)
                if on > 0.02:
                    d.rectangle([x0, y0, x1, y1], fill=rgba(col, 0.16 * on), outline=rgba(col, on), width=4)
                right, low = corner[0] == "r", corner[1] == "b"
                tx = R - 16 if right else L + 16
                if seen > 0.02:
                    for j, line in enumerate(label.split("\n")):
                        d.text((tx, (B - 56 if low else T + 26) + 30 * j), line, font=font(23), fill=rgba(WHITE, seen), anchor="rm" if right else "lm")
                if on > 0.02:
                    count = sum(1 for n in lit) if b.get("quad") == name else 0
                    d.text((tx, B - 110 if low else T + 116), str(count or ""), font=black(56), fill=rgba(col, on), anchor="rm" if right else "lm")

            last5 = view == "last5"
            order = sorted(t.index, key=lambda n: (n in lit, t.NET_RATING[n]))  # lit teams on top
            badges = ease("badges", b.get("badges", 0), 0)
            for i, n in enumerate(order):
                tx = xs(t["OFF_RATING5" if last5 else "OFF_RATING"][n])
                ty = ys(t["DEF_RATING5" if last5 else "DEF_RATING"][n])
                size, alpha, ring = 70, 1.0, 0.0
                if lit:
                    size, alpha, ring = (112 if len(lit) <= 3 else 90, 1.0, 1.0) if n in lit else (60, 0.2, 0.0)
                if view == "hook":
                    tx, ty = centre[0], centre[1] + 20
                    size, alpha, ring = (330, 1.0, 0.0) if n in lit else (0, 0.0, 0.0)
                elif bi == 1 and sec < i * 0.04 and n not in story[0]["lit"]:
                    continue  # teams appear one after the other when the map opens
                x = ease((n, "x"), tx, centre[0])
                y = ease((n, "y"), ty, centre[1])
                size = ease((n, "s"), size, 60 if bi == 0 and n in lit else 0)
                alpha = ease((n, "a"), alpha, 0)
                ring = ease((n, "r"), ring, 0)
                trail = ease((n, "t"), 1 if last5 and n in lit else 0, 0)
                if trail > 0.02:
                    start = (xs(t.OFF_RATING[n]), ys(t.DEF_RATING[n]))
                    dashed(d, start, (x, y), rgba(BLUE, trail), 4, 12)
                    d.ellipse([start[0] - 8, start[1] - 8, start[0] + 8, start[1] + 8], fill=rgba(BLUE, trail))
                put(img, n, x, y, size, alpha, ring)
                if badges > 0.02 and n in lit:
                    d.rounded_rectangle([x - 40, y + size * 0.36, x + 40, y + size * 0.36 + 32], radius=10, fill=rgba(GREEN, badges))
                    d.text((x, y + size * 0.36 + 16), f"{t.W[n]}-{t.L[n]}", font=font(24), fill=rgba(BG, badges), anchor="mm")

            a = ease("tag", 1 if last5 else 0, 0)
            if a > 0.02:
                d.rounded_rectangle([R - 220, T - 68, R, T - 16], radius=12, fill=rgba(BLUE, a))
                d.text((R - 110, T - 42), "LAST 5 GAMES", font=font(26), fill=rgba(BG, a), anchor="mm")

            for j, (text, col) in enumerate(b.get("hook", [])):
                a = min(max((sec - 0.7 - 1.1 * j) * 2.5, 0), 1)
                d.text((W / 2, 1120 + 100 * j + 30 * (1 - a) ** 3), text, font=black(76), fill=rgba(col, a), anchor="mm")

            if c:
                a = ease("card", 1, 0, 0.09)
                p = 1 - (1 - min(ease("age", 1, 0, 1 / (FPS * 0.9)), 1)) ** 3  # numbers count up
                y = 1340 + 70 * (1 - a)
                d.rounded_rectangle([70, y, W - 50, y + 275], radius=22, fill=rgba(PANEL, a))
                d.rounded_rectangle([70, y, 82, y + 275], radius=6, fill=rgba(BLUE, a))
                x = 112
                if c["logo"]:
                    put(img, c["logo"], 150, y + 58, 84, a)
                    x = 208
                    d = ImageDraw.Draw(img, "RGBA")
                d.text((x, y + 44), c["title"], font=black(40), fill=rgba(WHITE, a), anchor="lm")
                d.text((x, y + 90), c["sub"], font=font(25), fill=rgba(BLUE, a), anchor="lm")
                w = (W - 160) / len(c["stats"])
                for j, (value, fmt, label, note, col) in enumerate(c["stats"]):
                    x0 = 100 + j * w
                    d.rounded_rectangle([x0, y + 128, x0 + w - 14, y + 258], radius=12, fill=(30, 38, 49, round(255 * a)))
                    d.text((x0 + 16, y + 162), fmt.format(value * p), font=black(40), fill=rgba(col, a), anchor="lm")
                    d.text((x0 + 16, y + 204), label, font=font(21), fill=rgba(GREY, a), anchor="lm")
                    d.text((x0 + 16, y + 236), note, font=font(21), fill=rgba(BLUE, a), anchor="lm")
            for j, (n, text) in enumerate(b.get("rows", [])):
                a = min(max((sec - 0.3 - 0.9 * j) * 2.5, 0), 1)
                y = 1345 + 135 * j + 50 * (1 - a) ** 3
                if a > 0.02:
                    d.rounded_rectangle([70, y, W - 50, y + 118], radius=18, fill=rgba(PANEL, a))
                    put(img, n, 135, y + 59, 88, a)
                    d = ImageDraw.Draw(img, "RGBA")
                    d.text((200, y + 38), t.TEAM_NAME[n].upper(), font=black(32), fill=rgba(WHITE, a), anchor="lm")
                    d.text((200, y + 84), text, font=font(24), fill=rgba(GREEN, a), anchor="lm")
            if b.get("outro"):
                a = min(sec * 2, 1)
                d.text((110, 1360), "Where does your team sit?", font=black(52), fill=rgba(WHITE, a))
                d.text((110, 1440), "More NBA maps: github.com/Medil11", font=font(34), fill=rgba(BLUE, a))

            # captions: up to three words, the spoken one in yellow, each group pops in
            j = next((i for i, end in enumerate(b["ends"]) if sec < end), len(b["words"]) - 1)
            first = j // 3 * 3
            group = [w.upper().rstrip(".,:") for w in b["words"][first: first + 3]]
            since = sec - (b["ends"][first - 1] if first else 0)
            pop = 1 - (1 - min(since / 0.14, 1)) ** 3
            size = round(66 * (0.85 + 0.15 * pop))
            while d.textlength(" ".join(group), font=black(size)) > W - 90:
                size -= 2
            x = (W - d.textlength(" ".join(group), font=black(size))) / 2
            for i, word in enumerate(group):
                d.text((x, 1715), word, font=black(size), fill=rgba(YELLOW if first + i == j else WHITE, pop), anchor="ls",
                       stroke_width=6, stroke_fill=rgba((0, 0, 0), pop))
                x += d.textlength(word + " ", font=black(size))
            ff.stdin.write(img.tobytes())
        print(f"{bi + 1}/{len(story)}", flush=True)
    ff.stdin.close()
    assert ff.wait() == 0, "ffmpeg failed"
    Path("nba_map_script.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"nba_map.mp4: {total:.1f} s")


if __name__ == "__main__":
    main(*sys.argv[1:])
