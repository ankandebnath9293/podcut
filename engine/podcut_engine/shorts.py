"""Transcript of the final cut (Gemini) and Shorts: suggest -> approve -> render.

Shorts flow: the app asks for N suggestions of a type (valuable / viral / both). Gemini reads the
transcript and proposes clips as script only. The editor approves or rejects each; 'more' asks again,
excluding everything already suggested. Approved clips are rendered as finished 9:16 MP4s cropped on the
speaker's face, plus SRT captions and an editable Premiere sequence."""
import hashlib
import json
import os
import re
import subprocess
import tempfile

import numpy as np

from . import cuts, export_xml, media, speech, vision
from . import sync as syncmod
from .gemini import Gemini, GeminiError, GeminiTruncated

CHUNK_S = 600.0


def _h(*parts):
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:12]


def _srt_time(t):
    ms = int(round(max(0.0, t) * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def write_srt(path, segs, offset=0.0):
    with open(path, "w", encoding="utf-8") as f:
        for i, sg in enumerate(segs, 1):
            f.write(f"{i}\n{_srt_time(sg['start'] - offset)} --> {_srt_time(sg['end'] - offset)}\n{sg['text'].strip()}\n\n")


class Shorts:
    def __init__(self, job, key, model=None):
        self.job = job
        self.g = Gemini(key, model, emit=job.emit)
        self.res = job.load("result.json")
        self.an = job.load("analysis.json")
        if not self.res or not self.an:
            raise ValueError("Build the edit first; the transcript is made from the final cut.")
        if "export" not in self.res:
            raise ValueError("This edit was built with an older PodCut. Press Rebuild in Review & Export, then try again.")
        self.km = cuts.out_to_master([tuple(k) for k in self.res["kept"]])

    # ---------- transcript ----------
    def _mix_output_audio(self):
        """Final-cut audio (all mics, levelled) on the output timeline at 16 kHz, from the analysis cache."""
        job, an = self.job, self.an
        syncs = {s["id"]: s.get("audio_sync") or s["sync"] for s in an["sources"] if s.get("sync")}  # cached audio domain
        mics = [(sid, m) for sid, m in an["src_index"].items() if m["kind"] == "mic" and sid in syncs]
        if not mics:
            mics = [(sid, m) for sid, m in an["src_index"].items() if sid in syncs][:1]
        total = int(sum(self.km[1]) * media.AUDIO_SR) + 1
        out = np.zeros(total, np.float32)
        for sid, m in mics:
            x = media.load_audio(job._file(f"audio/{sid}_{m['fp']}.f32"))
            if not len(x):
                continue
            sy = syncs[sid]
            loud = np.percentile(np.abs(np.asarray(x[:: max(1, len(x) // 2_000_000)])), 99) + 1e-6
            g = 0.3 / loud
            for (ma, ln, os_) in zip(*self.km):
                la = syncmod.to_local(ma, sy["offset"], sy["drift"])
                i0, i1 = int(la * media.AUDIO_SR), int((la + ln) * media.AUDIO_SR)
                o0 = int(os_ * media.AUDIO_SR)
                lo = max(0, -i0)
                seg = np.asarray(x[max(0, i0):max(0, i1)], np.float32)
                n = min(len(seg), total - o0 - lo)
                if n > 0:
                    out[o0 + lo:o0 + lo + n] += g * seg[:n]
        return np.clip(out, -1, 1)

    def transcribe(self, language="Bangla"):
        job = self.job
        key = _h(self.res.get("clock"), json.dumps(self.res["kept"]), language)
        srt = os.path.join(job.export_dir, export_xml_name(job) + ".srt")
        cached = job.load("transcript.json")
        if cached and cached.get("key") == key:
            if not os.path.exists(srt):
                write_srt(srt, cached["segments"])
            return cached
        job.stage("transcribe", "Making the transcript with Gemini")
        audio = self._mix_output_audio()
        sr = media.AUDIO_SR
        total = len(audio) / sr
        bounds = [0.0]
        while total - bounds[-1] > CHUNK_S * 1.2:
            bounds.append(self._quiet_near(audio, bounds[-1] + CHUNK_S))
        bounds.append(total)
        # finished chunks are kept, so a rate limit or lost connection never costs the free quota twice
        part = job.load("transcript_parts.json")
        done = part["chunks"] if part and part.get("key") == key else {}
        segs = []
        for ci, (a, b) in enumerate(zip(bounds[:-1], bounds[1:])):
            if str(ci) not in done:
                done[str(ci)] = self._transcribe_chunk(audio, a, b, language)
                job.save("transcript_parts.json", {"key": key, "chunks": done})
            segs += done[str(ci)]
            job.progress("transcribe", (ci + 1) / (len(bounds) - 1))
        segs = self._snap_and_label(segs)
        if not segs:
            raise GeminiError("Gemini returned an empty transcript. Check that the mics have speech, then try again.")
        tx = {"key": key, "segments": segs}
        job.save("transcript.json", tx)
        write_srt(srt, segs)
        return tx

    def _transcribe_chunk(self, audio, a, b, language):
        sr = media.AUDIO_SR
        people = [p["name"] for p in self.job.p.get("people", [])]
        schema = {"type": "OBJECT", "properties": {"segments": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
            "start": {"type": "NUMBER"}, "end": {"type": "NUMBER"}, "text": {"type": "STRING"}},
            "required": ["start", "end", "text"]}}}, "required": ["segments"]}
        prompt = (f"Transcribe this podcast audio verbatim. The language is mostly {language}; write {language} "
                  f"in its own script and keep English words in English. Speakers: {', '.join(people)}. "
                  "Keep filler words (like উম, আ, মানে, আসলে) exactly as spoken. Split into sentence-sized segments "
                  "of at most 12 seconds. start and end are seconds from the beginning of THIS audio file.")
        with tempfile.TemporaryDirectory(prefix="tmp_", dir=self.job.cache) as tmpd:
            path = os.path.join(tmpd, "chunk.flac")
            subprocess.run([media.tool("ffmpeg"), "-nostdin", "-v", "error", "-y", "-f", "f32le", "-ar", str(sr), "-ac", "1",
                            "-i", "pipe:0", "-c:a", "flac", path], input=audio[int(a * sr):int(b * sr)].tobytes(), check=True)
            uri, name = self.g.upload(path, "audio/flac")
        try:
            res = self.g.generate_json([{"file_data": {"mime_type": "audio/flac", "file_uri": uri}}, {"text": prompt}], schema)
        except GeminiTruncated:
            if b - a < 120:
                raise
            mid = self._quiet_near(audio, (a + b) / 2, search=20.0)
            return self._transcribe_chunk(audio, a, mid, language) + self._transcribe_chunk(audio, mid, b, language)
        finally:
            self.g.delete(name)
        segs = []
        for sg in res.get("segments", []):
            try:
                s0, s1, text = float(sg["start"]) + a, float(sg["end"]) + a, str(sg["text"]).strip()
            except (KeyError, TypeError, ValueError):
                continue
            s0, s1 = max(a, s0), min(b, s1)
            if s1 > s0 and text:
                segs.append({"start": s0, "end": s1, "text": text})
        return segs

    def _quiet_near(self, audio, t, search=60.0):
        sr = media.AUDIO_SR
        a, b = int(t * sr), int(min(len(audio), (t + search) * sr))
        if b - a < sr:
            return t
        e = np.asarray(audio[a:b]).reshape(-1, sr // 10)[: (b - a) // (sr // 10)]
        lv = np.mean(e * e, axis=1)
        k = int(np.argmin(np.convolve(lv, np.ones(5), "same")))
        return t + k * 0.1

    def _snap_and_label(self, segs):
        """Gemini timestamps are approximate: snap edges to real speech edges and label the speaker from the mics."""
        job, an = self.job, self.an
        sp = np.load(job._file(an["speech_file"]))
        active, t0 = sp["active"], float(sp["t0"])
        persons = [str(x) for x in sp["persons"]]
        names = {p["id"]: p["name"] for p in job.p.get("people", [])}
        total = float(np.sum(self.km[1]))
        grid = np.arange(0, total, 0.01)
        T, _ = cuts.master_at(grid, self.km)
        idx = np.clip(((T - t0) / speech.HOP_S).astype(int), 0, active.shape[1] - 1)
        act = active[:, idx]
        anyv = act.any(axis=0)
        on = np.flatnonzero(np.diff(np.concatenate([[0], anyv.astype(np.int8)])) == 1) * 0.01
        off = np.flatnonzero(np.diff(np.concatenate([anyv.astype(np.int8), [0]])) == -1) * 0.01 + 0.01
        out = []
        for sg in sorted(segs, key=lambda x: x["start"]):
            s0, s1 = sg["start"], sg["end"]
            if len(on):
                c = on[np.argmin(np.abs(on - s0))]
                if abs(c - s0) < 1.0:
                    s0 = c
            if len(off):
                c = off[np.argmin(np.abs(off - s1))]
                if abs(c - s1) < 1.0:
                    s1 = c
            if s1 <= s0:
                continue
            k0, k1 = int(s0 / 0.01), max(int(s0 / 0.01) + 1, int(s1 / 0.01))
            share = act[:, k0:k1].sum(axis=1)
            who = persons[int(np.argmax(share))] if share.max() > 0 else None
            out.append({"start": round(s0, 2), "end": round(s1, 2), "text": sg["text"], "speaker": names.get(who, who)})
        return out

    # ---------- suggestions ----------
    def suggest(self, kind="both", count=5, language="Bangla"):
        job = self.job
        tx = self.transcribe(language)
        store = job.load("shorts.json", {"items": []})
        taken = [(it["start"], it["end"]) for it in store["items"]]
        lines = "\n".join(f"[{sg['start']:.1f}-{sg['end']:.1f}] {sg.get('speaker') or 'Speaker'}: {sg['text']}"
                          for sg in tx["segments"])
        want = {"valuable": "the MOST VALUABLE moments: clear insights, practical advice, strong opinions, memorable takeaways a viewer would save or share",
                "viral": "the MOST ENGAGING moments with the highest chance to go viral: a hook in the first 3 seconds, emotion, surprise, humour, controversy, a punchline or a bold claim",
                "both": "a mix of the most valuable AND the most viral-potential moments; label each one"}[kind]
        avoid = "; ".join(f"{a:.1f}-{b:.1f}" for a, b in taken) or "none"
        lo, hi = job.s["shorts_min"], job.s["shorts_max"]
        prompt = (f"You are a senior short-form video editor. From this podcast transcript (times in seconds), pick "
                  f"{count} clips for Reels/Shorts/TikTok: {want}. Each clip must be self-contained (makes sense with no "
                  f"context), start at the beginning of a sentence, end on a complete thought, and last {lo:.0f}-{hi:.0f} "
                  f"seconds. Do NOT overlap these already-suggested ranges: {avoid}. Prefer clips that open with a strong "
                  f"first line. Write title and why in English; hook = the clip's opening line quoted from the transcript.\n\n"
                  f"TRANSCRIPT:\n{lines}")
        schema = {"type": "OBJECT", "properties": {"shorts": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
            "title": {"type": "STRING"}, "hook": {"type": "STRING"}, "start": {"type": "NUMBER"}, "end": {"type": "NUMBER"},
            "category": {"type": "STRING", "enum": ["valuable", "viral"]}, "score": {"type": "NUMBER"},
            "why": {"type": "STRING"}}, "required": ["title", "start", "end", "category", "score", "why"]}}},
            "required": ["shorts"]}
        job.stage("shorts", "Finding Shorts with Gemini")
        res = self.g.generate_json([{"text": prompt}], schema)
        new = []
        segs = tx["segments"]
        nxt = max([it["n"] for it in store["items"]] + [0]) + 1
        for c in res.get("shorts", []):
            try:
                a, b = self._snap_range(float(c["start"]), float(c["end"]), segs, lo, hi)
            except (KeyError, TypeError, ValueError):
                continue
            if b - a < lo * 0.8 or any(min(b, y) - max(a, x) > 2.0 for x, y in taken):
                continue
            text = " ".join(sg["text"] for sg in segs if sg["end"] > a + 0.05 and sg["start"] < b - 0.05)
            item = {"n": nxt, "status": "pending", "kind_requested": kind, "title": c.get("title", ""),
                    "hook": c.get("hook", ""), "category": c.get("category", kind), "score": c.get("score", 0),
                    "why": c.get("why", ""), "start": a, "end": b, "duration": round(b - a, 2), "script": text}
            nxt += 1
            taken.append((a, b))
            new.append(item)
        store = job.load("shorts.json", {"items": []})  # approvals clicked while Gemini was thinking
        store["items"].extend(new)
        job.save("shorts.json", store)
        job.emit("done", stage="shorts_suggest", result=job._file("shorts.json"), added=len(new))
        return new

    def _snap_range(self, a, b, segs, lo, hi):
        if not segs:
            return a, b
        starts = np.array([s["start"] for s in segs])
        ends = np.array([s["end"] for s in segs])
        a2 = starts[np.argmin(np.abs(starts - a))]
        b2 = ends[np.argmin(np.abs(ends - b))]
        if b2 - a2 > hi:  # trim to the last sentence end that fits
            ok = ends[(ends > a2 + lo) & (ends <= a2 + hi)]
            b2 = ok.max() if len(ok) else a2 + hi
        return round(float(a2), 2), round(float(b2), 2)

    def set_status(self, decisions):
        store = self.job.load("shorts.json", {"items": []})
        for it in store["items"]:
            if str(it["n"]) in decisions:
                it["status"] = decisions[str(it["n"])]
        self.job.save("shorts.json", store)
        return store

    # ---------- render ----------
    def render(self, ids):
        job, an, res = self.job, self.an, self.res
        store = job.load("shorts.json", {"items": []})
        items = [it for it in store["items"] if it["n"] in ids]
        if not items:
            raise ValueError("No approved Shorts to render.")
        tx = job.load("transcript.json", {"segments": []})
        out_dir = os.path.join(job.export_dir, "Shorts")
        os.makedirs(out_dir, exist_ok=True)
        syncs = {s["id"]: s["sync"] for s in an["sources"] if s.get("sync")}
        infos = an["media"]
        angles = {a["id"]: a for a in res["angles"]}
        mic_parts = [(m["path"], syncs[sid], infos[m["path"]]["duration"], m["channel"]) for sid, m in an["src_index"].items()
                     if m["kind"] == "mic" and sid in syncs]
        sp = np.load(job._file(an["speech_file"]))
        active, t0 = sp["active"], float(sp["t0"])
        persons = [str(x) for x in sp["persons"]]
        produced = []
        for k, it in enumerate(items):
            job.stage("render", f"Rendering Short {k + 1} of {len(items)}")
            clips = self._clips(self._short_pieces(it["start"], it["end"], res["shots"], angles, active, t0, persons))
            base = os.path.join(out_dir, f"{it['n']:02d} {_slug(it['title'])}")
            self._render_mp4(base + ".mp4", clips, mic_parts, infos, lambda v: job.progress("render", (k + v) / len(items)))
            self._vertical_xml(base + ".xml", it, clips, infos)
            write_srt(base + ".srt", [s for s in tx["segments"] if s["end"] > it["start"] and s["start"] < it["end"]],
                      offset=it["start"])
            produced.append(base + ".mp4")
            fresh = job.load("shorts.json", store)  # keep approvals clicked while this was rendering
            for x in fresh["items"]:
                if x["n"] == it["n"]:
                    x.update(status="rendered", file=base + ".mp4")
            job.save("shorts.json", fresh)
        job.emit("done", stage="shorts_render", files=produced)
        return produced

    def _vertical_xml(self, path, it, clips, infos):
        """Editable 9:16 Premiere sequence of the Short (scaled to fill height; nudge position or use Auto Reframe)."""
        res, angles, kept, shots, pos = self.res, {}, [], [], 0.0
        for c in clips:
            angles.setdefault(c["angle"], {"name": c["angle"], "parts": [(p, s, d) for p, s, d, _, _ in self._cam(c["angle"])]})
            kept.append((c["T"], c["T"] + c["dur"]))
            shots.append({"start": pos, "end": pos + c["dur"], "angle": c["angle"]})
            pos += c["dur"]
        ex = res["export"]  # same Premiere-safe copies and mono mics as the main timeline
        xml, _ = export_xml.build_xml(it["title"] or f"Short {it['n']}", res["seq_fps"], 1080, 1920, {**infos, **ex["mono"]},
                                      kept, shots, angles, ex["mics"], style="cut", export_paths=ex["paths"], fill=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(xml)

    def _short_pieces(self, a, b, shots, angles, active, t0, persons):
        """Vertical needs close shots: wides/two-shots become the speaker's solo when there is one; otherwise
        the wide is cropped around the speaker's face."""
        out = []
        for sh in shots:
            s, e = max(a, sh["start"]), min(b, sh["end"])
            if e - s < 0.04:
                continue
            ang = angles[sh["angle"]]
            T0, _ = cuts.master_at(np.array([s]), self.km)
            Tm, _ = cuts.master_at(np.array([(s + e) / 2]), self.km)
            k = int((float(Tm[0]) - t0) / speech.HOP_S)
            spk = None
            if 0 <= k < active.shape[1]:
                win = active[:, max(0, k - 100):k + 100].sum(axis=1)
                spk = persons[int(np.argmax(win))] if win.max() > 0 else None
            target = ang
            if ang["kind"] != "solo" and spk and ("solo_" + spk) in angles:
                target = angles["solo_" + spk]
            # split at kept-segment boundaries (jump cuts) so each piece is continuous source time
            t = s
            while t < e - 0.02:
                _, i = cuts.master_at(np.array([t]), self.km)
                i = int(i[0])
                seg_end_out = self.km[2][i] + self.km[1][i]
                pe = min(e, seg_end_out)
                Tt, _ = cuts.master_at(np.array([t]), self.km)
                out.append({"T": float(Tt[0]), "dur": pe - t, "angle": target["id"], "edit_angle": ang["id"], "speaker": spk,
                            "shows": target["shows"], "solo": target["kind"] == "solo"})
                t = pe
        return [p for p in out if p["dur"] > 0.02]

    def _face_x(self, path, sy, sid, fp, T, dur, shows, speaker, solo):
        vfile = self.job._file(f"vision/{sid}_{fp}_{self.an['fps_sample']}.npz")
        if not os.path.exists(vfile):
            return 0.5
        vz = np.load(vfile)
        meta = json.loads(str(vz["meta"]))
        fps = float(vz["fps"])
        i0 = int(syncmod.to_local(T, sy["offset"], sy["drift"]) * fps)
        i1 = max(i0 + 1, int(syncmod.to_local(T + dur, sy["offset"], sy["drift"]) * fps))
        xs = []
        allx = [f[0] + f[2] / 2 for x in meta for f in x["faces"] if f[2] > 0.03]
        centers = None
        if not solo and allx and len(shows) > 1:
            centers = np.quantile(allx, (np.arange(len(shows)) + 0.5) / len(shows))
        for x in meta[max(0, i0):i1]:
            faces = [f for f in x["faces"] if f[2] > 0.03]
            if not faces:
                continue
            if solo or centers is None or speaker not in shows:
                f = max(faces, key=lambda f: f[2] * f[3])
                xs.append(f[0] + f[2] / 2)
            else:
                want = centers[shows.index(speaker)]
                f = min(faces, key=lambda f: abs(f[0] + f[2] / 2 - want))
                xs.append(f[0] + f[2] / 2)
        return float(np.median(xs)) if xs else (0.5 if centers is None or speaker not in shows else float(centers[shows.index(speaker)]))

    def _clips(self, pieces):
        """Pieces as real camera clips: follows split camera files, and when the chosen camera wasn't rolling
        uses the angle from the edit or any other that was."""
        out = []
        for pc in pieces:
            order = [pc["angle"], pc["edit_angle"]] + [a["id"] for a in self.res["angles"]]
            T, end = pc["T"], pc["T"] + pc["dur"]
            while end - T > 1e-3:
                hit = None
                for aid in order:
                    for p, s, d, sid, fp in self._cam(aid):
                        a, b = syncmod.to_master(0, s["offset"], s["drift"]), syncmod.to_master(d, s["offset"], s["drift"])
                        if a <= T < b - 0.02:
                            hit = (aid, p, s, sid, fp, b)
                            break
                    if hit:
                        break
                if not hit:
                    raise media.MediaError("No camera was recording during part of this Short. Reject it and pick another.")
                aid, p, s, sid, fp, b = hit
                e = min(end, b)
                ang = next(x for x in self.res["angles"] if x["id"] == aid)
                out.append(dict(pc, T=T, dur=e - T, angle=aid, shows=ang["shows"], solo=ang["kind"] == "solo",
                                path=p, sync=s, sid=sid, fp=fp))
                T = e
        # whole frames counted from the start, so picture, sound and the XML never drift apart
        fps, pos = export_xml.rate_of(self.res["seq_fps"])[2], 0.0
        for c in out:
            f0 = int(round(pos * fps))
            pos += c["dur"]
            c["frames"] = int(round(pos * fps)) - f0
            c["dur"] = c["frames"] / fps
        return [c for c in out if c["frames"] > 0]

    def _render_mp4(self, out, clips, mic_parts, infos, prog):
        ff = media.tool("ffmpeg")
        venc = ["-c:v", "h264_videotoolbox", "-b:v", "16M"] if _has_encoder("h264_videotoolbox") else \
            ["-c:v", "libx264", "-preset", "medium", "-crf", "18"]
        tb, ntsc, fps = export_xml.rate_of(self.res["seq_fps"])
        rate = f"{tb * 1000}/1001" if ntsc else str(tb)
        with tempfile.TemporaryDirectory(prefix="tmp_", dir=self.job.cache) as tmp:
            listfile = os.path.join(tmp, "list.txt")
            with open(listfile, "w") as lf:
                for i, c in enumerate(clips):
                    lt = max(0.0, syncmod.to_local(c["T"], c["sync"]["offset"], c["sync"]["drift"]))
                    W, H = infos[c["path"]]["width"], infos[c["path"]]["height"]
                    cw = min(W, int(round(H * 9 / 16 / 2)) * 2)
                    fx = self._face_x(c["path"], c["sync"], c["sid"], c["fp"], c["T"], c["dur"], c["shows"], c["speaker"], c["solo"])
                    x = int(np.clip(fx * W - cw / 2, 0, W - cw))
                    seg = os.path.join(tmp, f"v{i:04d}.mp4")
                    vf = (f"crop={cw}:{H}:{x}:0,scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,"
                          f"crop=1080:1920,setsar=1,fps={rate},tpad=stop_mode=clone:stop_duration=1")
                    r = subprocess.run([ff, "-nostdin", "-v", "error", "-y", "-ss", f"{lt:.4f}", "-t", f"{c['dur'] + 0.1:.4f}",
                                        "-i", c["path"], "-an", "-vf", vf, "-frames:v", str(c["frames"]), *venc,
                                        "-pix_fmt", "yuv420p", seg], capture_output=True, text=True)
                    if r.returncode != 0:
                        raise media.MediaError(f"Rendering a Short from {os.path.basename(c['path'])} failed: {r.stderr[-300:]}")
                    lf.write(f"file '{seg}'\n")
                    prog(0.8 * (i + 1) / len(clips))
            vcat = os.path.join(tmp, "video.mp4")
            r = subprocess.run([ff, "-nostdin", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", listfile, "-c", "copy",
                                vcat], capture_output=True, text=True)
            if r.returncode != 0:
                raise media.MediaError(f"Joining a Short failed: {r.stderr[-300:]}")
            # audio: every mic, same clips, mixed and loudness-normalised for phones (-14 LUFS)
            wav = os.path.join(tmp, "audio.wav")
            self._mix_mics_wav(wav, clips, mic_parts, fps)
            r = subprocess.run([ff, "-nostdin", "-v", "error", "-y", "-i", vcat, "-i", wav, "-map", "0:v", "-map", "1:a",
                                "-c:v", "copy", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "256k",
                                "-ar", "48000", "-shortest", "-movflags", "+faststart", out + ".part.mp4"],
                               capture_output=True, text=True)
            if r.returncode != 0:
                raise media.MediaError(f"Finishing a Short failed: {r.stderr[-300:]}")
            os.replace(out + ".part.mp4", out)
        prog(1.0)

    def _cam(self, angle_id):
        an = self.an
        syncs = {s["id"]: s["sync"] for s in an["sources"] if s.get("sync")}
        return [(m["path"], syncs[sid], an["media"][m["path"]]["duration"], sid, m["fp"])
                for sid, m in an["src_index"].items() if m["kind"] == "camera" and m["angle"] == angle_id and sid in syncs]

    def _mix_mics_wav(self, wav, clips, mic_parts, fps):
        sr = 48000
        total = int(round(sum(c["frames"] for c in clips) / fps * sr))
        mix = np.zeros(total, np.float32)
        ff = media.tool("ffmpeg")
        for path, sy, dur, ch in mic_parts:
            af = {"left": ["-af", "pan=mono|c0=c0"], "right": ["-af", "pan=mono|c0=c1"]}.get(ch, ["-ac", "1"])
            frames = 0
            for c in clips:
                pos = int(round(frames / fps * sr))
                frames += c["frames"]
                lt, ln = syncmod.to_local(c["T"], sy["offset"], sy["drift"]), c["frames"] / fps
                a, b = max(0.0, lt), min(dur, lt + ln)  # a split mic file may start or end inside the clip
                if b - a < 0.005:
                    continue
                r = subprocess.run([ff, "-nostdin", "-v", "error", "-ss", f"{a:.5f}", "-t", f"{b - a:.5f}", "-i", path,
                                    "-map", "0:a:0", *af, "-ar", str(sr), "-f", "f32le", "pipe:1"], capture_output=True)
                if r.returncode != 0:
                    raise media.MediaError(f"Couldn't read the sound of {os.path.basename(path)}: "
                                           f"{r.stderr.decode('utf-8', 'replace')[-300:]}")
                o = pos + int(round((a - lt) * sr))
                x = np.frombuffer(r.stdout, np.float32)[:max(0, total - o)]
                mix[o:o + len(x)] += x
        peak = np.max(np.abs(mix)) + 1e-9 if len(mix) else 1.0
        if peak > 0.98:
            mix *= 0.98 / peak
        subprocess.run([ff, "-nostdin", "-v", "error", "-y", "-f", "f32le", "-ar", str(sr), "-ac", "1", "-i", "pipe:0",
                        "-c:a", "pcm_s24le", wav], input=mix.tobytes(), check=True)


_enc = {}


def _has_encoder(name):
    if name not in _enc:
        r = subprocess.run([media.tool("ffmpeg"), "-v", "error", "-encoders"], capture_output=True, text=True)
        _enc[name] = f" {name} " in r.stdout
    return _enc[name]


def _slug(s):
    from .project import _safe
    return re.sub(r"[\s_]+", " ", _safe(s or "short"))[:60].strip(" .") or "short"


def export_xml_name(job):
    from .project import _safe
    return _safe(job.p.get("name") or "PodCut edit")
