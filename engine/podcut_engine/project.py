"""Job orchestration. A project is a JSON file written by the app:

{ "id", "name", "mode": "podcast"|"talking_head", "quality": "precise"|"fast", "performance": "max"|"balanced"|"gentle",
  "people": [{"id", "name", "role": "host"|"guest", "mics": [{"path", "channel": "mix"|"left"|"right"}], "camera": [paths]}],
  "angles": [{"id", "name", "kind": "two_shot"|"wide", "shows": [person ids, left to right], "files": [paths]}],
  "settings": {...}, "trim": {"start", "end"} | null, "keep_breaks": [indexes], "export_dir", "cache_dir" }

Every stage writes its result atomically into the cache, keyed by what it depends on, so a crash, sleep
or unplugged drive resumes from the last finished stage instead of starting over."""
import concurrent.futures as cf
import hashlib
import json
import os
import time
import unicodedata

import numpy as np

from . import cuts, director, export_xml, media, speech, vision
from . import sync as syncmod
from .governor import Governor

ENGINE_VERSION = "1.0.1"

DEFAULTS = {
    "min_shot": 2.0, "wide_every": 45.0, "reaction_cutaways": False, "open_wide": True, "lead": 0.2,
    "backchannel_max": 1.0, "switch_cost": 2.5, "bleed_margin_db": 6.0,
    "cut_silences": True, "min_silence": 0.8, "pad": 0.25,
    "export_style": "stacked", "punch_in": 115.0, "premiere_safe_copies": True,
    "shorts_min": 20.0, "shorts_max": 75.0,
}


def _h(*parts):
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:12]


class Job:
    def __init__(self, project_path, emit):
        self.path = project_path
        with open(project_path, encoding="utf-8") as f:
            self.p = json.load(f)
        self.emit = emit
        pid = self.p.get("id") or _h(project_path)
        self.cache = self.p.get("cache_dir") or os.path.expanduser(f"~/Library/Caches/PodCut/{pid}")
        os.makedirs(os.path.join(self.cache, "audio"), exist_ok=True)
        os.makedirs(os.path.join(self.cache, "vision"), exist_ok=True)
        self.s = dict(DEFAULTS, **(self.p.get("settings") or {}))
        self.gov = Governor(self.p.get("performance", "balanced"), emit, os.path.join(self.cache, "PAUSE"))
        self.gov.apply_nice()
        self.export_dir = self.p.get("export_dir") or os.path.join(self.cache, "export")
        os.makedirs(self.export_dir, exist_ok=True)

    # ---------- helpers ----------
    def _file(self, name):
        return os.path.join(self.cache, name)

    def save(self, name, obj):
        tmp = self._file(name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)
        os.replace(tmp, self._file(name))

    def load(self, name, default=None):
        try:
            with open(self._file(name), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            return default

    def stage(self, key, label):
        self.gov.wait_if_paused()
        self.emit("stage", stage=key, label=label)

    def progress(self, key, v):
        self.gov.wait_if_paused()
        self.emit("progress", stage=key, value=round(float(v), 4))

    def sources(self):
        """Flat list of every file with its role."""
        out = []
        for person in self.p.get("people", []):
            for m in person.get("mics", []):
                m = m if isinstance(m, dict) else {"path": m}
                ch = m.get("channel", "mix")
                out.append({"id": "s" + _h(m["path"], ch), "path": m["path"], "kind": "mic", "owner": person["id"],
                            "channel": ch, "label": f"{person['name']} mic"})
            for i, path in enumerate(person.get("camera", [])):
                out.append({"id": "c" + _h(path, "solo_" + person["id"]), "path": path, "kind": "camera", "angle": "solo_" + person["id"],
                            "angle_kind": "solo", "channel": "mix", "part": i, "label": f"{person['name']} camera"})
        for ang in self.p.get("angles", []):
            for i, path in enumerate(ang.get("files", [])):
                out.append({"id": "c" + _h(path, ang["id"]), "path": path, "kind": "camera", "angle": ang["id"],
                            "angle_kind": ang.get("kind", "two_shot"), "channel": "mix", "part": i,
                            "label": ang.get("name", ang["id"])})
        seen, uniq = set(), []
        for s in out:
            if s["id"] not in seen:
                seen.add(s["id"])
                uniq.append(s)
        return uniq

    def angles(self):
        res = []
        for person in self.p.get("people", []):
            if person.get("camera"):
                res.append({"id": "solo_" + person["id"], "name": f"{person['name']} solo", "kind": "solo",
                            "shows": [person["id"]]})
        for ang in self.p.get("angles", []):
            if ang.get("files"):
                res.append({"id": ang["id"], "name": ang.get("name", ang["id"]), "kind": ang.get("kind", "two_shot"),
                            "shows": list(ang.get("shows") or [p["id"] for p in self.p.get("people", [])])})
        return res

    # ---------- analyze ----------
    def analyze(self):
        srcs = self.sources()
        if not srcs:
            raise ValueError("Add at least one person with a mic or camera file.")
        warnings = []

        self.stage("probe", "Checking files")
        infos = {}
        for i, s in enumerate(srcs):
            info = media.probe(s["path"])
            infos[s["path"]] = info
            s["duration"] = info["duration"]
            if s["kind"] == "camera" and not info["has_video"]:
                raise ValueError(f"{os.path.basename(s['path'])} was added as a camera but has no video.")
            if not info["has_audio"]:
                warnings.append({"code": "no_audio", "source": s["id"],
                                 "message": f"{os.path.basename(s['path'])} has no audio, so it can't be synced by sound. It will be left out."})
            if info.get("vfr"):
                warnings.append({"code": "vfr", "source": s["id"],
                                 "message": f"{os.path.basename(s['path'])} has a variable frame rate (phone/screen recording). Cuts may drift a frame; convert to constant frame rate if you see that."})
            self.progress("probe", (i + 1) / len(srcs))
        for s in srcs:
            s["fp"] = media.fingerprint(s["path"])

        self.stage("extract", "Reading audio and frames from the drive")
        fps_sample = 2.0 if self.p.get("quality", "precise") == "precise" else 1.0
        total = sum(infos[s["path"]]["duration"] for s in srcs) or 1
        done = {s["id"]: 0.0 for s in srcs}

        def work(s):
            info = infos[s["path"]]
            apath = self._file(f"audio/{s['id']}_{s['fp']}.f32")
            vpath = self._file(f"vision/{s['id']}_{s['fp']}_{fps_sample}.npz")
            need_audio = info["has_audio"] and not os.path.exists(apath)
            need_vision = s["kind"] == "camera" and not os.path.exists(vpath)
            if not need_audio and not need_vision:
                done[s["id"]] = info["duration"]
                return
            fa = vision.FrameAnalyzer()
            samples = []

            def on_frame(i, t, rgb):
                r = fa.analyze(rgb)
                samples.append(r)
                if i % 40 == 0:
                    self.gov.checkpoint()

            def on_prog(v):
                done[s["id"]] = v * info["duration"]
                self.progress("extract", sum(done.values()) / total)

            media.extract(s["path"], apath if need_audio else None, info,
                          frames_fps=fps_sample if need_vision else 0.0, channel=s["channel"],
                          threads=self.gov.ffmpeg_threads(), on_frame=on_frame, on_progress=on_prog)
            if need_vision:
                motion = np.array([x["motion_map"] for x in samples], np.float16) if samples else np.zeros((0, 9, 16), np.float16)
                meta = json.dumps([{"faces": x["faces"], "hands": x["hands"]} for x in samples])
                np.savez_compressed(vpath + ".tmp.npz", motion=motion, meta=np.array(meta), fps=np.array(fps_sample),
                                    vision=np.array(vision.HAVE_VISION))
                os.replace(vpath + ".tmp.npz", vpath)
            done[s["id"]] = info["duration"]

        order = sorted(srcs, key=lambda s: -infos[s["path"]]["duration"])
        with cf.ThreadPoolExecutor(max_workers=self.gov.workers(len(order))) as ex:
            futs = {ex.submit(work, s): s for s in order}
            try:
                for f in cf.as_completed(futs):
                    f.result()  # re-raise decoding errors with the file name in the message
            except BaseException:
                ex.shutdown(wait=False, cancel_futures=True)  # don't read the other files before reporting it
                raise
        self.progress("extract", 1.0)

        self.stage("sync", "Syncing everything by sound")
        audio = {}
        for s in srcs:
            if infos[s["path"]]["has_audio"]:
                audio[s["id"]] = media.load_audio(self._file(f"audio/{s['id']}_{s['fp']}.f32"))
        sync_key = _h(ENGINE_VERSION, *sorted(f"{s['id']}{s['fp']}" for s in srcs if s["id"] in audio))
        cached = self.load("sync.json")
        if cached and cached.get("key") == sync_key:
            ref, syncs = cached["ref"], cached["syncs"]
        else:
            ref, syncs = syncmod.sync_all([s for s in srcs if s["id"] in audio], audio,
                                          on_progress=lambda v: self.progress("sync", v))
            self.save("sync.json", {"key": sync_key, "ref": ref, "syncs": syncs})
        audio_syncs = syncs  # audio-sample domain, used with the cached audio
        # convert to each file's picture timeline: audio sample 0 sits at audio_shift seconds of the clip
        syncs = {k: dict(v, offset=v["offset"] - infos[next(s["path"] for s in srcs if s["id"] == k)].get("audio_shift", 0.0))
                 for k, v in audio_syncs.items()}
        for s in srcs:
            sy = syncs.get(s["id"])
            if sy and sy["method"] != "reference" and (sy["confidence"] < 8 or (sy.get("residual_ms") or 0) > 25):
                warnings.append({"code": "weak_sync", "source": s["id"],
                                 "message": f"Sync for {os.path.basename(s['path'])} is uncertain. Check it on the timeline."})

        self.stage("speech", "Finding who talks when")
        persons = [p["id"] for p in self.p.get("people", [])]
        ranges = {}
        for s in srcs:
            if s["id"] in syncs:
                sy = syncs[s["id"]]
                ranges[s["id"]] = (syncmod.to_master(0, sy["offset"], sy["drift"]),
                                   syncmod.to_master(s["duration"], sy["offset"], sy["drift"]))
        t0 = min(a for a, _ in ranges.values())
        t1 = max(b for _, b in ranges.values())
        n = int((t1 - t0) / speech.HOP_S) + 1
        mic_parts = {}
        for p in persons:
            parts = [s for s in srcs if s["kind"] == "mic" and s["owner"] == p and s["id"] in syncs]
            if not parts:  # no lav for this person: fall back to their own camera's audio
                parts = [s for s in srcs if s.get("angle") == "solo_" + p and s["id"] in syncs]
                if parts:
                    warnings.append({"code": "no_mic", "message": f"{self._pname(p)} has no mic file; using their camera audio, so speaker detection is less exact."})
            mic_parts[p] = parts
        persons_with = [p for p in persons if mic_parts[p]]
        if not persons_with:
            raise ValueError("No person has a usable mic or camera audio, so PodCut can't tell who is talking.")
        sp_key = _h(sync_key, n, t0, self.s["bleed_margin_db"], *[f"{p}:{','.join(x['id'] for x in mic_parts[p])}" for p in persons_with])
        sp_file = self._file(f"speech_{sp_key}.npz")
        if not os.path.exists(sp_file):
            d = speech.detect_parts(persons_with, {p: [(audio[x["id"]], audio_syncs[x["id"]]) for x in mic_parts[p]] for p in persons_with},
                                    t0, n, self.s["bleed_margin_db"], on_progress=lambda v: self.progress("speech", v))
            np.savez_compressed(sp_file + ".tmp.npz", active=d["active"], snr=d["snr"], energy=d["energy"],
                                persons=np.array(persons_with), t0=np.array(t0))
            os.replace(sp_file + ".tmp.npz", sp_file)
        sp = np.load(sp_file)
        active = sp["active"]

        self.stage("show", "Finding where the show starts and ends")
        cov_lo, cov_hi = t0, t1
        groups = {}
        for s in srcs:
            if s["id"] not in ranges:
                continue
            key = s.get("owner") if s["kind"] == "mic" else s.get("angle")
            a, b = ranges[s["id"]]
            g = groups.setdefault(key, [a, b])
            g[0], g[1] = min(g[0], a), max(g[1], b)
        for k, (a, b) in groups.items():  # every voice must be recorded; one camera stopping early is fine
            if k in persons:
                cov_lo, cov_hi = max(cov_lo, a), min(cov_hi, b)
        cams = [g for k, g in groups.items() if k not in persons]
        if cams:
            cov_lo, cov_hi = max(cov_lo, min(a for a, _ in cams)), min(cov_hi, max(b for _, b in cams))
        if cov_hi - cov_lo < 10:
            cov_lo, cov_hi = t0, t1
            warnings.append({"code": "no_overlap", "message": "The files barely overlap in time. Check that they belong to the same recording."})
        show = speech.show_range(active, t0, (cov_lo, cov_hi))
        names = {s.get("owner") if s["kind"] == "mic" else s.get("angle"): s["label"] for s in srcs}
        for k, (a, b) in groups.items():
            if a > show["start"] + 60 or b < show["end"] - 60 or (k in persons and b < max(g[1] for g in groups.values()) - 300):
                warnings.append({"code": "partial", "message": f"{names[k]} started late or stopped early, so it doesn't cover the whole recording."})
        out_srcs = []
        for s in srcs:
            sy = syncs.get(s["id"])
            out_srcs.append({"id": s["id"], "path": s["path"], "label": s["label"], "kind": s["kind"],
                             "owner": s.get("owner"), "angle": s.get("angle"), "duration": s["duration"],
                             "start": ranges.get(s["id"], (None,))[0], "end": ranges.get(s["id"], (None, None))[1],
                             "sync": sy, "audio_sync": audio_syncs.get(s["id"])})
        analysis = {"engine": ENGINE_VERSION, "t0": t0, "t1": t1, "reference": ref, "sources": out_srcs,
                    "show": {"start": show["start"], "end": show["end"]}, "breaks": show["breaks"],
                    "coverage": [cov_lo, cov_hi], "warnings": warnings, "speech_file": os.path.basename(sp_file),
                    "persons": persons_with, "fps_sample": fps_sample, "media": infos,
                    "src_index": {s["id"]: {k: s[k] for k in ("path", "fp", "kind", "channel")} | {"angle": s.get("angle"), "owner": s.get("owner")} for s in srcs}}
        self.save("analysis.json", analysis)
        self.emit("done", stage="analyze", result=self._file("analysis.json"))
        return analysis

    def _pname(self, pid):
        return next((p["name"] for p in self.p.get("people", []) if p["id"] == pid), pid)

    # ---------- build ----------
    def build(self):
        an = self.load("analysis.json")
        if not an:
            raise ValueError("Run the analysis first.")
        sp = np.load(self._file(an["speech_file"]))
        active, energy, t0 = sp["active"], sp["energy"], float(sp["t0"])
        persons = [str(x) for x in sp["persons"]]
        syncs = {s["id"]: s["sync"] for s in an["sources"] if s.get("sync")}
        infos = an["media"]
        now = {(s["id"], s["kind"], s.get("owner"), s.get("angle")) for s in self.sources()}
        if now != {(k, v["kind"], v["owner"], v["angle"]) for k, v in an["src_index"].items()}:
            raise ValueError("The files changed, or this project was analyzed by an older PodCut. Go to People & Files and press Re-analyze.")
        trim = self.p.get("trim") or {}
        start = float(trim.get("start", an["show"]["start"]))
        end = float(trim.get("end", an["show"]["end"]))
        keep_breaks = set(self.p.get("keep_breaks") or [])
        cut_breaks = [b for i, b in enumerate(an["breaks"]) if i not in keep_breaks]

        angles = self.angles()
        if not angles:
            raise ValueError("Add at least one camera.")
        parts_by_angle = {a["id"]: [] for a in angles}
        for sid_, meta in an["src_index"].items():
            if meta["kind"] == "camera" and sid_ in syncs and meta["angle"] in parts_by_angle:
                parts_by_angle[meta["angle"]].append((meta["path"], syncs[sid_], infos[meta["path"]]["duration"], sid_, meta["fp"]))
        angles = [a for a in angles if parts_by_angle[a["id"]]]
        if not angles:
            raise ValueError("No camera could be synced. Check that the cameras recorded sound.")

        prim = angles[0]
        pinfo = infos[parts_by_angle[prim["id"]][0][0]]
        seq_fps = pinfo.get("fps") or 30.0
        W, H = pinfo.get("width") or 1920, pinfo.get("height") or 1080
        _, _, real = export_xml.rate_of(seq_fps)

        self.stage("cuts", "Removing silences")
        kept = cuts.kept_ranges(active, energy, t0, (start, end), real, self.s["cut_silences"], self.s["min_silence"],
                                self.s["pad"], cut_breaks,
                                keep_breaks=[b for i, b in enumerate(an["breaks"]) if i in keep_breaks])
        if not kept:
            raise ValueError("Nothing left after trimming. Widen the start/end points.")
        km = cuts.out_to_master(kept)
        total_out = float(np.sum(km[1]))

        self.stage("direct", "Choosing camera angles")
        N = max(1, int(np.ceil(total_out / director.STEP)))
        out_t = np.arange(N) * director.STEP
        T, _ = cuts.master_at(out_t, km)
        Tl, _ = cuts.master_at(np.minimum(out_t + self.s["lead"], total_out - 1e-3), km)
        held, group, exch, inv = director.speaker_states(active, None, t0, Tl, lead=0.0,
                                                         backchannel_max=self.s["backchannel_max"])
        avail = np.zeros((len(angles), N), bool)
        bad, fronts = [], []
        markers = []
        for ai, ang in enumerate(angles):
            b = {p: np.zeros(N, np.float32) for p in ang["shows"]}
            why = {p: np.array([""] * N, dtype=object) for p in ang["shows"]}
            fr_acc = {p: [] for p in ang["shows"]}
            for path, sy, dur, sid_, fp in parts_by_angle[ang["id"]]:
                a = syncmod.to_master(0, sy["offset"], sy["drift"])
                e = syncmod.to_master(dur, sy["offset"], sy["drift"])
                m = (T >= a) & (T < e)
                avail[ai] |= m
                vfile = self._file(f"vision/{sid_}_{fp}_{an['fps_sample']}.npz")
                if not os.path.exists(vfile) or not m.any():
                    continue
                vz = np.load(vfile, allow_pickle=False)
                meta = json.loads(str(vz["meta"]))
                samples = [{"faces": x["faces"], "hands": x["hands"], "motion_map": mm.astype(np.float32)}
                           for x, mm in zip(meta, vz["motion"])]
                pb, pw, pf = vision.person_badness(samples, ang["shows"], ang["kind"] == "solo")
                idx = np.clip(np.round(syncmod.to_local(T[m], sy["offset"], sy["drift"]) * float(vz["fps"])).astype(int),
                              0, max(0, len(samples) - 1))
                for p in ang["shows"]:
                    if len(samples):
                        b[p][m] = pb[p][idx]
                        why[p][m] = np.array(pw[p], dtype=object)[idx]
                    fr_acc[p].append(pf[p])
            ang["front"] = {p: float(np.mean(v)) if v else 0.5 for p, v in fr_acc.items()}
            ang["_why"] = why
            bad.append(b)
        cut_steps = np.zeros(N, bool)
        for os_ in km[2][1:]:
            cut_steps[min(N - 1, int(round(os_ / director.STEP)))] = True

        talking = self.p.get("mode") == "talking_head"
        if talking:
            ang = angles[0]
            shots = [{"start": 0.0, "end": round(total_out, 3), "angle": ang["id"], "kind": ang["kind"]}]
            # bad moments become markers so the editor can cover them with B-roll
            p0 = ang["shows"][0]
            for s_, e_ in speech._runs(bad[0][p0] >= 0.6):
                if (e_ - s_) * director.STEP >= 0.8:
                    markers.append({"t": s_ * director.STEP, "name": "Check: " + (ang["_why"][p0][s_] or "bad moment"),
                                    "comment": "Consider B-roll or a cut here"})
        else:
            shots = director.direct(angles, persons, held, group, exch, inv, avail, bad, self.s, cut_steps)
            director.snap_to_joins(shots, km[2][1:])
            # moments where every option looked bad: flag for a human look
            for sh in shots:
                ai = next(i for i, a in enumerate(angles) if a["id"] == sh["angle"])
                k0, k1 = int(sh["start"] / director.STEP), int(sh["end"] / director.STEP)
                worst = np.max([bad[ai][p][k0:k1] for p in angles[ai]["shows"]], axis=0) if k1 > k0 else np.zeros(0)
                for s_, e_ in speech._runs(worst >= 0.85):
                    if (e_ - s_) * director.STEP >= 1.0:
                        p = max(angles[ai]["shows"], key=lambda q: bad[ai][q][k0 + s_])
                        markers.append({"t": (k0 + s_) * director.STEP,
                                        "name": "Check: " + (angles[ai]["_why"][p][k0 + s_] or "bad moment"),
                                        "comment": f"{self._pname(p)} on {angles[ai]['name']}; no better angle was free"})
        for w in an["warnings"]:
            if w["code"] == "weak_sync":
                markers.append({"t": 0.0, "name": "Check sync", "comment": w["message"]})

        self.stage("export", "Writing the Premiere timeline")
        export_paths = {}
        export_infos = dict(infos)
        audio_syncs = {s["id"]: s.get("audio_sync") or s["sync"] for s in an["sources"] if s.get("sync")}
        mics = []
        media_dir = os.path.join(self.export_dir, "PodCut Media")
        for person in self.p.get("people", []):
            parts = []
            for m in person.get("mics", []):
                m = m if isinstance(m, dict) else {"path": m}
                sid_ = "s" + _h(m["path"], m.get("channel", "mix"))
                if sid_ not in syncs:
                    continue
                info, ch, fp = infos[m["path"]], m.get("channel", "mix"), an["src_index"][sid_]["fp"]
                if ch != "mix":
                    # one side of a stereo recorder: its own mono file, so two people on one file stay separate
                    wav = self._split_channel(m["path"], ch, media_dir, fp)
                    export_infos[wav] = dict(info, path=wav, has_video=False, channels=1)
                    parts.append((wav, audio_syncs[sid_], info["duration"]))
                    continue
                parts.append((m["path"], syncs[sid_], info["duration"]))
                if self.s["premiere_safe_copies"] and media.premiere_unsafe(info):
                    export_paths[m["path"]] = media.rewrap_for_premiere(m["path"], media_dir, info, fp)
            if parts:
                mics.append((f"{person['name']} mic", parts))
        if self.s["premiere_safe_copies"]:
            for ang in angles:
                for path, _, _, _, fp in parts_by_angle[ang["id"]]:
                    if media.premiere_unsafe(infos[path]):
                        export_paths[path] = media.rewrap_for_premiere(path, media_dir, infos[path], fp)
        ang_map = {a["id"]: {"name": a["name"], "parts": [(x[0], x[1], x[2]) for x in parts_by_angle[a["id"]]]} for a in angles}
        name = self.p.get("name") or "PodCut edit"
        xml, frames = export_xml.build_xml(name, seq_fps, W, H, export_infos, kept, shots, ang_map, mics, markers,
                                           "cut" if talking else self.s["export_style"],
                                           self.s["punch_in"] if talking else None, export_paths)
        xml_path = os.path.join(self.export_dir, _safe(name) + ".xml")
        with open(xml_path + ".tmp", "w", encoding="utf-8") as f:
            f.write(xml)
        os.replace(xml_path + ".tmp", xml_path)

        share = {}
        for sh in shots:
            share[sh["angle"]] = share.get(sh["angle"], 0) + sh["end"] - sh["start"]
        clock = an["speech_file"]  # same files, same sync: master times still mean the same moments
        self._carry_shorts(self.load("result.json"), kept, clock)
        result = {"xml": xml_path, "clock": clock, "kept": kept, "shots": shots, "markers": markers, "seq_fps": seq_fps,
                  "width": W, "height": H, "final_duration": total_out, "original_duration": end - start,
                  "silences_removed": max(0, len(kept) - 1), "switches": max(0, len(shots) - 1),
                  "angle_share": {k: round(v / max(total_out, 1e-6), 3) for k, v in share.items()},
                  "angles": [{"id": a["id"], "name": a["name"], "kind": a["kind"], "shows": a["shows"]} for a in angles],
                  "persons": persons, "frames": frames,
                  "export": {"paths": export_paths, "mics": mics, "mono": {k: v for k, v in export_infos.items() if k not in infos}}}
        self.save("result.json", result)
        self.emit("done", stage="build", result=self._file("result.json"), xml=xml_path)
        return result

    def _carry_shorts(self, old, kept, clock):
        """Shorts are stored in final-cut time. After a rebuild, move them to where the same words are now."""
        store = self.load("shorts.json")
        if not store or not old:
            return
        items = []
        if old.get("clock", clock) == clock:
            before = cuts.out_to_master([tuple(k) for k in old["kept"]])
            for it in store["items"]:
                (a, b), _ = cuts.master_at(np.array([it["start"], it["end"] - 1e-3]), before)
                a, b = round(cuts.out_at(float(a), kept), 2), round(cuts.out_at(float(b) + 1e-3, kept), 2)
                if b - a >= 0.5 * it["duration"]:  # otherwise most of it was cut out of the show
                    items.append(dict(it, start=a, end=b, duration=round(b - a, 2)))
        store["items"] = items
        self.save("shorts.json", store)

    def _split_channel(self, path, channel, out_dir, fp):
        os.makedirs(out_dir, exist_ok=True)
        out = os.path.join(out_dir, f"{os.path.splitext(os.path.basename(path))[0]}_{channel}_{fp[:6]}.wav")
        if not os.path.exists(out):
            import subprocess
            pan = "pan=mono|c0=c0" if channel == "left" else "pan=mono|c0=c1"
            r = subprocess.run([media.tool("ffmpeg"), "-nostdin", "-v", "error", "-y", "-i", path, "-map", "0:a:0",
                                "-af", pan, "-c:a", "pcm_s24le", out + ".part.wav"], capture_output=True, text=True)
            if r.returncode != 0:
                raise media.MediaError(f"Couldn't split the {channel} channel of {os.path.basename(path)}: {r.stderr[-200:]}")
            os.replace(out + ".part.wav", out)
        return out


def _safe(name):
    """File name from a title. Combining marks stay, or Bangla vowel signs would turn into underscores."""
    return "".join(c if c.isalnum() or c in " -_." or unicodedata.category(c)[0] == "M" else "_" for c in name).strip() or "PodCut edit"
