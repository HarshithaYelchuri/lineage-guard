"""Build the explainer video: narrate, time each scene to its narration, record frames, encode.

    python build.py [--preview SECONDS,...]

Needs Windows (System.Speech for the voice), Microsoft Edge, and a Python with `playwright`
and `imageio-ffmpeg`. Writes out/explainer.mp4 and out/explainer-standalone.html.
"""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import wave
from pathlib import Path

HERE = Path(__file__).parent
OUT = HERE / "out"
FPS = 30
VOICE = "Microsoft David Desktop"
GAP, LEAD, TAIL = 0.35, 0.6, 1.0  # seconds: between sentences, before a scene's first, after its last

# (scene, [(caption, spoken)]) - spoken is the caption unless the voice needs help with a word
SCRIPT = [
    ("title", [("LineageGuard.", "Lineage Guard."),
               ("Rename a column, and know what breaks before you merge.", None)]),
    ("problem", [("A data warehouse is a chain of SQL models: raw tables feed models, and models feed reports.", None),
                 ("Rename one column in a raw table…", "Rename one column in a raw table,"),
                 ("…and models further down stop building. Often in someone else's code, found after the merge.",
                  "and models further down stop building. Often in someone else's code, found after the merge.")]),
    ("resolve", [("LineageGuard reads the SQL of every model.", "Lineage Guard reads the SQL of every model."),
                 ("It binds every column name to the column it reads: in SELECT, WHERE, JOIN, everywhere.", None),
                 ("And it tracks what each SELECT * carries from one file to the next.",
                  "And it tracks what each select star carries from one file to the next.")]),
    ("impact", [("Ask it what a rename would do.", None),
                ("Two models must be edited.", None),
                ("Two pass the new name along through a star.", None),
                ("Seven are only blocked until their parents are fixed, and three reports are at risk.", None),
                ("For every edit, it shows the exact line, and the fix.", None)]),
    ("check", [("In a pull request, it compares your branch with main.", None),
               ("If a rename leaves a reader behind, the check fails, and marks each line to edit.", None),
               ("Fix them, and it passes.", None)]),
    ("explorer", [("The same answer as a web page: click a column, choose drop or rename, and the graph lights up.", None)]),
    ("judge", [("How do we know it is right? The database is the judge.", None),
               ("Every column of every table is dropped, then renamed, and DuckDB rebuilds everything that reads it.",
                "Every column of every table is dropped, then renamed, and Duck D B rebuilds everything that reads it."),
               ("3,131 changes, across three projects.", "Three thousand, one hundred and thirty one changes, across three projects.")]),
    ("results", [("On OHDSI's dbt-synthea, 87 models written by other people, grep scores 0.68, and sqlglot's own lineage at most 0.58.",
                  "On Odyssey's D B T synthea, eighty seven models written by other people, grep scores point six eight, and sequel glot's own lineage, at most point five eight."),
                 ("LineageGuard agrees with the database on every change.", "Lineage Guard agrees with the database on every single change."),
                 ("And every suggested rename fix, applied, builds again: 609 of 609.",
                  "And every suggested rename fix, applied, builds again. Six hundred and nine, of six hundred and nine.")]),
    ("speed", [("A what-if answer takes under a quarter of a millisecond.", None),
               ("And a generated project with 100,000 columns builds in under eight seconds.",
                "And a generated project with a hundred thousand columns builds in under eight seconds.")]),
    ("outro", [("It measures what stops building, not whether the numbers are right, and only DuckDB SQL so far.",
                "It measures what stops building, not whether the numbers are right, and only Duck D B SQL, so far."),
               ("LineageGuard. Know what breaks, and which lines to fix.", "Lineage Guard. Know what breaks, and which lines to fix.")]),
]


def narrate() -> list[list[tuple[str, Path, float]]]:
    """One WAV per sentence, spoken by the Windows voice. Returns (caption, file, seconds) per scene."""
    voice_dir = OUT / "voice"
    voice_dir.mkdir(parents=True, exist_ok=True)
    jobs, scenes = [], []
    for s, (scene, lines) in enumerate(SCRIPT):
        scenes.append([])
        for i, (caption, spoken) in enumerate(lines):
            path = voice_dir / f"{s:02d}-{scene}-{i}.wav"
            jobs.append({"file": str(path), "text": spoken or caption})
            scenes[-1].append((caption, path))
    (OUT / "voice.json").write_text(json.dumps(jobs), encoding="utf-8")
    ps = f"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$s.SelectVoice('{VOICE}'); $s.Rate = 1
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(24000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
foreach ($j in (Get-Content -Raw -Encoding UTF8 '{OUT / "voice.json"}' | ConvertFrom-Json)) {{
  $s.SetOutputToWaveFile($j.file, $fmt); $s.Speak($j.text)
}}
$s.SetOutputToNull()
"""
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
    return [[(c, p, _seconds(p)) for c, p in scene] for scene in scenes]


def _seconds(path: Path) -> float:
    with wave.open(str(path)) as w:
        return w.getnframes() / w.getframerate()


def timeline(narration) -> dict:
    scenes, at = [], 0.0
    for (scene, _), lines in zip(SCRIPT, narration):
        t, cues = LEAD, []
        for caption, path, dur in lines:
            cues.append({"t": round(t, 3), "dur": round(dur, 3), "text": caption, "file": str(path)})
            t += dur + GAP
        length = t - GAP + TAIL + (3.0 if scene == "explorer" else 0)  # the pointer needs a moment there
        scenes.append({"id": scene, "start": round(at, 3), "dur": round(length, 3), "cues": cues})
        at += length
    return {"scenes": scenes, "total": round(at, 3)}


def mix_voice(tl: dict, target: Path) -> None:
    """One narration track, each sentence placed at its cue."""
    with wave.open(tl["scenes"][0]["cues"][0]["file"]) as w:
        rate, width, channels = w.getframerate(), w.getsampwidth(), w.getnchannels()
    track = bytearray(int(tl["total"] * rate) * width * channels)
    for scene in tl["scenes"]:
        for cue in scene["cues"]:
            with wave.open(cue["file"]) as w:
                frames = w.readframes(w.getnframes())
            start = int((scene["start"] + cue["t"]) * rate) * width * channels
            track[start:start + len(frames)] = frames
    with wave.open(str(target), "wb") as w:
        w.setnchannels(channels), w.setsampwidth(width), w.setframerate(rate)
        w.writeframes(bytes(track))


def page(tl: dict, explorer_png: str, audio: str) -> str:
    data = (HERE / "demo-data.json").read_text(encoding="utf-8")
    public = {"scenes": [{k: v for k, v in s.items()} | {"cues": [{k: c[k] for k in ("t", "dur", "text")} for c in s["cues"]]} for s in tl["scenes"]],
              "total": tl["total"]}
    html = (HERE / "explainer.html").read_text(encoding="utf-8")
    return (html.replace("/*@TIMELINE@*/null", json.dumps(public)).replace("/*@DATA@*/null", data)
            .replace("@EXPLORER_PNG@", explorer_png).replace("@AUDIO@", audio))


def record(html: Path, video: Path, audio: Path, total: float, only: list[float] | None = None) -> None:
    import imageio_ffmpeg
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        tab = browser.new_page(viewport={"width": 1920, "height": 1080})
        tab.goto(html.as_uri() + "?capture=1")
        tab.wait_for_function("window.ready === true")
        if only:  # stills, to look at before recording the whole thing
            for t in only:
                tab.evaluate(f"render({t})")
                tab.screenshot(path=str(OUT / f"still-{t:06.2f}.png"))
            browser.close()
            return
        ffmpeg = subprocess.Popen(
            [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(FPS), "-c:v", "mjpeg", "-i", "-",
             "-i", str(audio), "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart", str(video)],
            stdin=subprocess.PIPE)
        frames = int(total * FPS)
        for f in range(frames):
            tab.evaluate(f"render({f / FPS})")
            ffmpeg.stdin.write(tab.screenshot(type="jpeg", quality=92))
            if f % (FPS * 10) == 0:
                print(f"  {f / FPS:.0f} of {total:.0f} s", flush=True)
        ffmpeg.stdin.close()
        ffmpeg.wait()
        browser.close()


def main() -> None:
    OUT.mkdir(exist_ok=True)
    narration = narrate()
    tl = timeline(narration)
    (OUT / "timeline.json").write_text(json.dumps(tl, indent=1), encoding="utf-8")
    mix_voice(tl, OUT / "narration.wav")
    png = HERE.parent.parent / "docs" / "explorer.png"
    (OUT / "explorer.html").write_text(page(tl, png.as_uri(), "narration.wav"), encoding="utf-8")
    print(f"{len(tl['scenes'])} scenes, {tl['total']:.1f} s")

    if "--preview" in sys.argv:
        times = [float(x) for x in sys.argv[sys.argv.index("--preview") + 1].split(",")]
        record(OUT / "explorer.html", None, None, tl["total"], only=times)
        return

    record(OUT / "explorer.html", OUT / "explainer.mp4", OUT / "narration.wav", tl["total"])
    # one file that plays anywhere: the picture and the voice inside the page
    m4a = OUT / "narration.m4a"
    import imageio_ffmpeg
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(OUT / "narration.wav"), "-c:a", "aac", "-b:a", "96k", str(m4a)], check=True)
    inline = lambda path, mime: f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode()  # noqa: E731
    (OUT / "explainer-standalone.html").write_text(page(tl, inline(png, "image/png"), inline(m4a, "audio/mp4")), encoding="utf-8")
    print("wrote", OUT / "explainer.mp4", "and", OUT / "explainer-standalone.html")


if __name__ == "__main__":
    main()
