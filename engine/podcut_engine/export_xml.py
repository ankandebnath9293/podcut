"""Premiere Pro / DaVinci timeline as Final Cut Pro 7 XML (xmeml v4): File > Import in Premiere.
Every cut is a real edit on the original media; nothing is rendered.

style "stacked": one video track per angle, only the chosen angle enabled at each moment, so an editor
switches angle by enabling a different clip. style "cut": a single video track."""
import os
from urllib.parse import quote
from xml.sax.saxutils import escape

from .sync import to_local, to_master


def rate_of(fps):
    """(timebase, ntsc, real_fps) for a frame rate like 59.94."""
    for tb in (24, 30, 60, 120):
        if abs(fps - tb * 1000 / 1001) < 0.02:
            return tb, True, tb * 1000 / 1001
    tb = int(round(fps))
    return tb, False, float(tb)


def rate_xml(fps):
    tb, ntsc, _ = rate_of(fps)
    return f"<rate><timebase>{tb}</timebase><ntsc>{'TRUE' if ntsc else 'FALSE'}</ntsc></rate>"


def pathurl(p):
    return "file://localhost" + quote(os.path.abspath(p))


class Builder:
    def __init__(self, media, seq_fps, size=None, fill=False):
        self.size, self.fill = size, fill  # sequence (width, height); fill crops (9:16), otherwise the whole picture fits
        self.media = media  # path -> probe info
        self.defined = set()
        self.ids = {}
        self.n = 0
        self.seq_fps = seq_fps

    def file_xml(self, path, export_path=None):
        fid = self.ids.setdefault(path, f"file-{len(self.ids) + 1}")
        if fid in self.defined:
            return f'<file id="{fid}"/>'
        self.defined.add(fid)
        info = self.media[path]
        p = export_path or path
        fps = info.get("fps") or self.seq_fps
        dur = int(round(info["duration"] * rate_of(fps)[2]))
        vid = ""
        if info.get("has_video"):
            vid = (f"<video><samplecharacteristics>{rate_xml(fps)}<width>{info['width']}</width>"
                   f"<height>{info['height']}</height></samplecharacteristics></video>")
        aud = ""
        if info.get("has_audio"):
            ch = info.get("channels") or 2
            aud = (f"<audio><samplecharacteristics><depth>24</depth><samplerate>{info.get('sample_rate') or 48000}"
                   f"</samplerate></samplecharacteristics><channelcount>{ch}</channelcount></audio>")
        return (f'<file id="{fid}"><name>{escape(os.path.basename(p))}</name><pathurl>{escape(pathurl(p))}</pathurl>'
                f"{rate_xml(fps)}<duration>{dur}</duration><media>{vid}{aud}</media></file>")

    def clip(self, path, name, start, end, src_in_s, kind, enabled=True, export_path=None, scale=None, track_index=1):
        """start/end: sequence frames; src_in_s: source seconds at the clip's first frame."""
        self.n += 1
        info = self.media[path]
        if kind == "video":
            fps = info.get("fps") or self.seq_fps
        else:
            fps = self.seq_fps  # audio clip in/out are counted in sequence frames
        real = rate_of(fps)[2]
        seq_real = rate_of(self.seq_fps)[2]
        dur = int(round(info["duration"] * real))
        length = int(round((end - start) / seq_real * real))
        cin = max(0, min(int(round(src_in_s * real)), dur - length))  # never outside the media
        cout = cin + length
        filt = ""
        if kind == "video" and self.size and info.get("width") and info.get("height"):
            # Premiere places clips at their own pixel size, so a 4K camera in a 1080p sequence needs 50%
            fit = (max if self.fill else min)(self.size[0] / info["width"], self.size[1] / info["height"])
            if scale or abs(fit - 1) > 0.005:
                scale = (scale or 100.0) * fit
        if scale and kind == "video":
            filt = ("<filter><effect><name>Basic Motion</name><effectid>basic</effectid><effectcategory>motion"
                    "</effectcategory><effecttype>motion</effecttype><mediatype>video</mediatype>"
                    f"<parameter><parameterid>scale</parameterid><name>Scale</name><valuemin>0</valuemin>"
                    f"<valuemax>1000</valuemax><value>{scale:.2f}</value></parameter></effect></filter>")
        src = ""
        if kind == "audio":
            src = f"<sourcetrack><mediatype>audio</mediatype><trackindex>{track_index}</trackindex></sourcetrack>"
        return (f'<clipitem id="clipitem-{self.n}"><name>{escape(name)}</name>'
                f"<enabled>{'TRUE' if enabled else 'FALSE'}</enabled><duration>{dur}</duration>{rate_xml(fps)}"
                f"<start>{start}</start><end>{end}</end><in>{cin}</in><out>{cout}</out>"
                f"{self.file_xml(path, export_path)}{src}{filt}</clipitem>")


def _spans(parts, a, e, T, real):
    """(seq_frame, n_frames, path, sync, master_T) for every stretch of [a, e) that some part was recording.
    Holes are skipped, never fatal. Between split files a hole of about a frame (sync jitter) is bridged with a
    one-frame clip, so there is no black flash and the clips around it stay exactly in sync."""
    parts = sorted(((to_master(0.0, s["offset"], s["drift"]), to_master(dur, s["offset"], s["drift"]), path, s)
                    for path, s, dur in parts), key=lambda p: p[0])
    seen = False
    while a < e:
        n = 1
        for start, end, path, s in parts:
            early = (start - T) * real  # frames until this file starts
            if early <= (2.5 if seen else 0.5) and (end - T) * real >= 0.99:
                if early <= 0.5:
                    n = min(e - a, max(1, int((end - T) * real + 0.01)))
                    if s["drift"]:  # start a new clip before drift adds up to half a frame
                        n = min(n, max(1, int(0.5 / abs(s["drift"]))))
                yield a, n, path, s, T
                seen = True
                break
        else:
            seen = False
        a += n
        T += n / real


def build_xml(name, seq_fps, width, height, media, kept, shots, angles, mics, markers=(), style="stacked",
              punch_in=None, export_paths=None, fill=False):
    """kept: [(master_a, master_b)]; shots: [{start, end (output s), angle}]; angles: {id: {name, parts}};
    mics: [(label, parts)] with parts = [(path, sync, duration)]; markers: [{t (output s), name, comment}].
    punch_in: e.g. 115 -> alternate 100% / 115% at each jump cut (talking-head mode)."""
    export_paths = export_paths or {}
    b = Builder(media, seq_fps, (width, height), fill)
    _, _, real = rate_of(seq_fps)
    # integer frame layout of kept segments
    segs = []
    pos = 0
    for a, e in kept:
        nf = int(round((e - a) * real))
        if nf > 0:
            segs.append((pos, pos + nf, a))
            pos += nf
    total = pos
    shot_frames = [(int(round(s["start"] * real)), int(round(s["end"] * real)), s["angle"]) for s in shots]
    if shot_frames:
        shot_frames[-1] = (shot_frames[-1][0], max(shot_frames[-1][1], total), shot_frames[-1][2])

    def pieces():
        """(seq_start, seq_end, master_at_start, angle, seg_index) for every kept segment x shot overlap."""
        for si, (fs, fe, ma) in enumerate(segs):
            for ss, se, ang in shot_frames:
                a, e = max(fs, ss), min(fe, se)
                if e > a:
                    yield a, e, ma + (a - fs) / real, ang, si

    def video_clips(angle_id, enabled_fn):
        parts = angles[angle_id]["parts"]
        out = []
        for a, e, T, ang, si in pieces():
            for x, n, path, sy, TT in _spans(parts, a, e, T, real):
                out.append(b.clip(path, angles[angle_id]["name"], x, x + n, to_local(TT, sy["offset"], sy["drift"]),
                                  "video", enabled_fn(ang), export_paths.get(path)))
        return out

    vtracks = []
    if style == "cut" or len(angles) == 1:
        clips = []
        for a, e, T, ang, si in pieces():
            sc = (punch_in if si % 2 else 100.0) if punch_in else None
            for x, n, path, sy, TT in _spans(angles[ang]["parts"], a, e, T, real):
                clips.append(b.clip(path, angles[ang]["name"], x, x + n, to_local(TT, sy["offset"], sy["drift"]),
                                    "video", True, export_paths.get(path), sc))
        vtracks = [clips]
    else:
        for aid in angles:
            vtracks.append(video_clips(aid, lambda ang, aid=aid: ang == aid))

    atracks = []
    for label, parts in mics:
        clips = []
        for fs, fe, ma in segs:
            for x, n, path, sy, T in _spans(parts, fs, fe, ma, real):
                clips.append(b.clip(path, label, x, x + n, to_local(T, sy["offset"], sy["drift"]), "audio",
                                    True, export_paths.get(path)))
        atracks.append(clips)

    mk = "".join(f"<marker><name>{escape(m['name'])}</name><comment>{escape(m.get('comment', ''))}</comment>"
                 f"<in>{int(round(m['t'] * real))}</in><out>-1</out></marker>" for m in markers)
    vxml = "".join(f"<track>{''.join(t)}<enabled>TRUE</enabled><locked>FALSE</locked></track>" for t in vtracks)
    axml = "".join(f"<track>{''.join(t)}<enabled>TRUE</enabled><locked>FALSE</locked></track>" for t in atracks)
    tc = (f"<timecode>{rate_xml(seq_fps)}<string>00:00:00:00</string><frame>0</frame>"
          f"<displayformat>NDF</displayformat></timecode>")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n<xmeml version="4">'
            f'<sequence id="sequence-1"><name>{escape(name)}</name><duration>{total}</duration>{rate_xml(seq_fps)}{tc}'
            f"<media><video><format><samplecharacteristics>{rate_xml(seq_fps)}<width>{width}</width>"
            f"<height>{height}</height><pixelaspectratio>square</pixelaspectratio><fielddominance>none"
            f"</fielddominance></samplecharacteristics></format>{vxml}</video>"
            f"<audio><numOutputChannels>2</numOutputChannels><format><samplecharacteristics><depth>24</depth>"
            f"<samplerate>48000</samplerate></samplecharacteristics></format>{axml}</audio></media>{mk}"
            "</sequence></xmeml>\n"), total
